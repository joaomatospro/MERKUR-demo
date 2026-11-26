"""Finance sheets: read bank exports and your own spreadsheets (CSV or Excel .xlsx) without extra software.

Columns are matched once per layout (by header names); the same layout is imported automatically next time.
"""
import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree as ET

from . import budget as B

SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    file        TEXT NOT NULL,              -- name in data/media
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now')),
    layout_key  TEXT NOT NULL DEFAULT '',
    header_row  INTEGER NOT NULL DEFAULT 0,
    mapping     TEXT NOT NULL DEFAULT ''     -- JSON {date, description, amount | debit, credit}; '' = not matched yet
);
CREATE TABLE IF NOT EXISTS sheet_rows (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sheet_id    INTEGER NOT NULL,
    date        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount      REAL NOT NULL,              -- negative = money out
    sent        TEXT NOT NULL DEFAULT ''     -- 'spending:<id>' or 'income:<id>' once sent to Budget
);
CREATE INDEX IF NOT EXISTS sheet_rows_sheet ON sheet_rows(sheet_id);
CREATE TABLE IF NOT EXISTS sheet_layouts (
    layout_key  TEXT PRIMARY KEY,
    header_row  INTEGER NOT NULL,
    mapping     TEXT NOT NULL
);
"""

ROLES = [("date", "Date"), ("description", "Description"), ("amount", "Amount (+ in, - out)"),
         ("debit", "Money out column"), ("credit", "Money in column")]
KEYWORDS = {
    "date": ["data mov", "data valor", "data", "date", "dia", "fecha"],
    "description": ["descri", "movimento", "description", "details", "detalhe", "concept", "merchant", "item", "nome", "name"],
    "amount": ["montante", "valor", "amount", "importe", "quantia", "total"],
    "debit": ["débito", "debito", "debit", "saída", "saida", "out", "despesa"],
    "credit": ["crédito", "credito", "credit", "entrada", "in", "receita"],
}


def init(conn):
    conn.executescript(SCHEMA)


# ---------- reading files ----------

def read_table(data, filename):
    if filename.lower().endswith((".xlsx", ".xlsm")):
        return read_xlsx(data)
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:5000]
    delim = max([";", ",", "\t"], key=sample.count)
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delim)]


def read_xlsx(data):
    """First worksheet of an .xlsx file as rows of strings and numbers."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    sheet = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))[0]
    rows = []
    for row in ET.fromstring(z.read(sheet)).iter("{%s}row" % ns["m"]):
        cells = {}
        for c in row.findall("m:c", ns):
            col = re.match(r"[A-Z]+", c.get("r", "A")).group(0)
            idx = 0
            for ch in col:
                idx = idx * 26 + ord(ch) - 64
            t, v = c.get("t"), c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter("{%s}t" % ns["m"]))
            elif v is not None and v.text is not None:
                try:
                    val = float(v.text)
                except ValueError:
                    val = v.text
            else:
                val = ""
            cells[idx - 1] = val
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


# ---------- understanding columns ----------

def find_header(rows):
    for i, row in enumerate(rows[:20]):
        texts = [c for c in row if isinstance(c, str) and c.strip() and not re.fullmatch(r"[-0-9.,/ €]+", c)]
        if len(texts) >= 2 and len(texts) >= len([c for c in row if str(c).strip()]) * 0.6:
            return i
    return 0


def layout_key(header):
    return "|".join(str(h).strip().lower() for h in header)


def guess_mapping(header):
    names = [str(h).strip().lower() for h in header]
    mapping, used = {}, set()
    for i, n in enumerate(names):
        if "saldo" in n or "balance" in n:
            used.add(i)  # running balance is never the amount
    for role in ("date", "debit", "credit", "amount", "description"):
        if role == "amount" and ("debit" in mapping or "credit" in mapping):
            continue
        for word in KEYWORDS[role]:
            hit = next((i for i, n in enumerate(names) if i not in used and word in n
                        and not (role in ("debit", "credit") and len(word) <= 3 and n != word)
                        and not (role == "amount" and ("data" in n or "date" in n))), None)
            if hit is not None:
                mapping[role] = hit
                used.add(hit)
                break
    return mapping


def mapping_ok(m):
    return "date" in m and ("amount" in m or "debit" in m or "credit" in m)


def ai_mapping(header, samples):
    from .ai import ask_json
    system = ("You map spreadsheet columns. Answer only JSON like "
              '{"date": 0, "description": 2, "amount": 4} using 0-based column numbers. '
              'Use "debit" and "credit" instead of "amount" when money out and money in are separate columns. '
              "Leave out roles that do not exist.")
    user = "Header: " + json.dumps([str(h) for h in header], ensure_ascii=False) + "\nRows:\n" + "\n".join(
        json.dumps([str(c) for c in r], ensure_ascii=False) for r in samples)
    raw = ask_json(system, user, timeout=120)
    return {k: int(v) for k, v in raw.items() if k in dict(ROLES) and str(v).lstrip("-").isdigit() and 0 <= int(v) < len(header)}


# ---------- values ----------

def parse_date(v):
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel day number
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    s = str(v).strip().split(" ")[0]
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%Y/%m/%d", "%d-%m-%y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def parse_signed(v):
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v).strip().replace("€", "").replace("EUR", "").replace(" ", "").replace("\xa0", "")
    if not s:
        return None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")")) or s.endswith("-")
    s = s.strip("-()+")
    try:
        val = B.parse_amount(s)
    except ValueError:
        return None
    return -val if neg else val


def extract(rows, header_row, mapping):
    out = []
    for row in rows[header_row + 1:]:
        cell = lambda role: row[mapping[role]] if role in mapping and mapping[role] < len(row) else ""
        d = parse_date(cell("date"))
        if not d:
            continue
        if "amount" in mapping:
            amt = parse_signed(cell("amount"))
        else:
            out_v, in_v = parse_signed(cell("debit")) or 0, parse_signed(cell("credit")) or 0
            amt = round(abs(in_v) - abs(out_v), 2) if (out_v or in_v) else None
        if amt is None or amt == 0:
            continue
        out.append((d, str(cell("description")).strip()[:200], amt))
    return out


def store_rows(conn, sheet_id, rows, header_row, mapping):
    conn.execute("DELETE FROM sheet_rows WHERE sheet_id=? AND sent=''", (sheet_id,))
    conn.executemany("INSERT INTO sheet_rows(sheet_id, date, description, amount) VALUES (?,?,?,?)",
                     [(sheet_id, d, desc, a) for d, desc, a in extract(rows, header_row, mapping)])
    conn.execute("UPDATE sheets SET mapping=?, header_row=? WHERE id=?", (json.dumps(mapping), header_row, sheet_id))
    key = conn.execute("SELECT layout_key FROM sheets WHERE id=?", (sheet_id,)).fetchone()["layout_key"]
    conn.execute("INSERT INTO sheet_layouts VALUES (?,?,?) ON CONFLICT(layout_key) DO UPDATE SET "
                 "header_row=excluded.header_row, mapping=excluded.mapping", (key, header_row, json.dumps(mapping)))
    conn.commit()


# ---------- monthly trackers: your own list of bills and debts, not a bank statement ----------

MONTH_NAMES = [("january", "jan", "janeiro"), ("february", "feb", "fevereiro", "fev"), ("march", "mar", "março", "marco"),
               ("april", "apr", "abril", "abr"), ("may", "maio", "mai"), ("june", "jun", "junho"), ("july", "jul", "julho"),
               ("august", "aug", "agosto", "ago"), ("september", "sep", "sept", "setembro", "set"),
               ("october", "oct", "outubro", "out"), ("november", "nov", "novembro"), ("december", "dec", "dezembro", "dez")]
TRACKER_DEST = [("bill", "Bill this month"), ("loan", "Loan"), ("credit", "Credit"), ("owed", "Friends and family"), ("income", "Money in")] + \
    [("spend:" + c, "Spent · " + c) for c in B.CATEGORIES] + [("skip", "Leave out")]
PERSONAL = ["friend", "amigo", "amiga", "parents", "pais", "mãe", "mae", "pai", "family", "família", "familia", "mom", "mum",
            "dad", "brother", "sister", "irmão", "irmao", "irmã", "irma", "avó", "avo", "tio", "tia", "uncle", "aunt", "girlfriend", "namorada"]
RECURRING = ["rent", "renda", "phone", "telem", "internet", "subscription", "subscri", "assinatura", "insurance", "seguro",
             "gym", "ginásio", "electric", "eletricidade", "luz", "água", "water", "gas", "netflix", "spotify", "icloud",
             "condomínio", "condominio", "tv", "mensalidade"]
SPEND_CATS = [("groceries", ["groceries", "grocery", "food", "supermerc", "mercado", "continente", "pingo", "lidl", "aldi", "comida"]),
              ("eating out", ["dinner", "lunch", "restaur", "jantar", "almoço", "almoco", "coffee", "café", "takeaway", "glovo"]),
              ("transport", ["fuel", "combust", "gasolina", "gasóleo", "train", "comboio", "uber", "bolt", "taxi", "metro", "bus",
                             "toll", "portage", "parking", "estaciona", "car", "carro", "tire", "tyre", "pneu", "motorcycle", "mota"]),
              ("health", ["pharm", "farmác", "farmac", "doctor", "médico", "medico", "injection", "dentist", "hospital"]),
              ("fun", ["book", "livro", "cinema", "concert", "game", "jogo", "bilhete"]),
              ("tech", ["apple", "laptop", "phone case", "cable", "cabo", "headphone"]),
              ("home", ["ikea", "leroy", "home", "casa"])]


def _has_word(text, words):
    """True when one of `words` starts a word in `text` (short words must be the whole word, so 'car' is not 'card')."""
    for w in words:
        pat = r"(?<!\w)" + re.escape(w) + (r"" if len(w) >= 5 else r"s?(?!\w)")
        if re.search(pat, text):
            return True
    return False


def tracker_columns(header):
    names = [str(h).strip().lower() for h in header]

    def find(words, avoid=()):
        for i, n in enumerate(names):
            if any(w in n for w in words) and not any(a in n for a in avoid):
                return i
        return None
    return {"name": find(["item", "name", "nome", "descri", "conta", "despesa", "bill"]),
            "amount": find(["amount", "due", "valor", "montante", "quantia", "value", "price", "custo"], avoid=["date", "data"]),
            "paid": find(["paid", "pago", "pay"], avoid=["date", "data"]),
            "date": find(["date", "data"]),
            "notes": find(["note", "nota", "obs", "comment", "coment"])}


def is_tracker(rows, header_row):
    """A list of bills and debts (Item, Amount due, Paid?, Notes) rather than a bank statement with a date on every row."""
    if header_row >= len(rows):
        return False
    c = tracker_columns(rows[header_row])
    if c["name"] is None or c["amount"] is None or (c["paid"] is None and c["notes"] is None):
        return False
    if c["date"] is not None:
        dated = sum(1 for r in rows[header_row + 1:] if c["date"] < len(r) and parse_date(r[c["date"]]))
        if dated >= max(3, (len(rows) - header_row) // 2):
            return False
    return True


def sheet_month(name, rows, fallback):
    """'YYYY-MM' named in the file name or the first rows ('September 2026', 'Setembro_2026'), else `fallback`."""
    texts = [name] + [str(c) for r in rows[:5] for c in r if isinstance(c, str)]
    for t in texts:
        low = re.sub(r"[_\-.]", " ", t.lower())
        year = re.search(r"\b(20\d\d)\b", low)
        if not year:
            continue
        for i, words in enumerate(MONTH_NAMES, 1):
            if any(re.search(r"(?<!\w)" + w + r"(?!\w)", low) for w in words):
                return f"{year.group(1)}-{i:02d}"
    return fallback


def _number_after(text, words):
    for w in words:
        m = re.search(w + r"[^0-9]{0,12}?([0-9][0-9.,\s]*[0-9]|[0-9])", text, re.I)
        if m:
            try:
                return B.parse_amount(m.group(1).replace(" ", ""))
            except ValueError:
                pass
    return None


def read_notes(text):
    """What a note says about a debt: balance left, yearly rate %, and which installment this is."""
    low = str(text).lower()
    balance = _number_after(low, ["balance", "saldo", "principal", "capital", "em dívida", "em divida", "total owed",
                                  "owed", "remaining", "restante", "falta pagar", "falta"])
    rate = None
    m = re.search(r"(?:tan|taeg|apr|rate|juros?)\s*:?\s*([0-9]+(?:[.,][0-9]+)?)\s*%", low)
    if m:
        rate = float(m.group(1).replace(",", "."))
    inst = None
    m = re.search(r"(\d+)\s*(?:st|nd|rd|th|ª|º|a|o)?\s+(?:of|de)\s+(\d+)", low)
    if m and 0 < int(m.group(1)) <= int(m.group(2)) <= 120:
        inst = (int(m.group(1)), int(m.group(2)))
    else:
        m = re.search(r"\b(?:final|last|última|ultima)\s+(?:of|de)\s+(\d+)", low)
        if m:
            inst = (int(m.group(1)), int(m.group(1)))
    return balance, rate, inst


def payoff(balance, monthly, rate=None):
    """(months, total paid) to clear `balance` paying `monthly`, with yearly interest `rate` %. None if it never ends."""
    if not rate:
        months = max(1, -(-int(round(balance * 100)) // int(round(monthly * 100))))
        return months, round(balance, 2)
    r = rate / 100 / 12
    left, months, total = balance, 0, 0.0
    while left > 0.005:
        left *= 1 + r
        pay = min(monthly, left)
        left -= pay
        total += pay
        months += 1
        if months > 600:
            return None
    return months, round(total, 2)


def _cell(row, i):
    return row[i] if i is not None and i < len(row) else ""


def tracker_rows(rows, header_row, month):
    """Each line of a bills and debts sheet with a suggested place in Budget.

    Returns dicts: name, amount, dest (a TRACKER_DEST key), months and total (loans and credit; for friends and family
    total is what you owe now), date, note.
    """
    c = tracker_columns(rows[header_row])
    head = layout_key(rows[header_row])
    out, section, income_seen = [], "", False
    for row in rows:
        filled = [x for x in row if str(x).strip()]
        if not filled or layout_key(row) == head:
            continue
        label = next((str(x).strip() for x in row if isinstance(x, str) and x.strip()), "")
        low = label.lower()
        if len(filled) == 1 and label:
            section = low
            if any(w in low for w in ("summary", "resumo", "how to use", "como usar")):
                break
            continue
        if not label or "subtotal" in low or low.startswith("total"):
            continue
        if _has_word(low, ["income", "salary", "salário", "salario", "ordenado", "rendimento", "receita"]):
            amt = next((parse_signed(x) for x in row if isinstance(x, (int, float)) or parse_signed(x)), None)
            if amt and not income_seen:
                income_seen = True
                out.append({"name": label, "amount": abs(amt), "dest": "income", "months": "", "total": "",
                            "date": month + "-01", "note": ""})
            continue
        amt = parse_signed(_cell(row, c["amount"]))
        if not amt:
            continue
        amt = abs(amt)
        note = str(_cell(row, c["notes"])).strip()
        paid = str(_cell(row, c["paid"])).strip().lower() in ("yes", "y", "sim", "s", "x", "✓", "✔", "true", "1", "1.0", "pago", "paid")
        d = parse_date(_cell(row, c["date"])) or month + "-01"
        item = {"name": label[:80], "amount": amt, "dest": "", "months": "", "total": "", "date": d, "note": note, "before": 0}
        text = low + " " + note.lower()
        balance, rate, inst = read_notes(note)
        debtish = any(w in section for w in ("debt", "dívida", "divida", "loan", "crédito", "credito")) or \
            _has_word(low, ["loan", "card", "cartão", "cartao", "klarna", "empréstimo", "emprestimo", "credit", "crédito", "repayment"])
        if re.search(r"\b(skip|skipped|cancel)", text):
            item["dest"] = "skip"
        elif debtish and _has_word(low, PERSONAL):
            item.update(dest="owed", total=balance or amt)
        elif debtish and (balance or inst):
            if inst:
                months, total = inst[1] - inst[0] + 1, round(amt * (inst[1] - inst[0] + 1), 2)
                item["before"] = inst[0] - 1
            else:
                plan = payoff(balance, amt, rate)
                months, total = plan if plan else (1, amt)
            item.update(months=months, total=total,
                        dest="loan" if _has_word(text, ["loan", "empréstimo", "emprestimo", "principal", "repayment", "owed"])
                        or (rate and not _has_word(text, ["card", "cartão", "cartao"])) else "credit")
        elif debtish or _has_word(text, RECURRING) or not paid:
            item["dest"] = "bill"
        else:
            item["dest"] = "spend:" + next((cat for cat, words in SPEND_CATS if _has_word(low, words)), "other")
        out.append(item)
    return out
