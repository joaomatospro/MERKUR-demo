"""Drop folder: Claude (or anything else) puts JSON files in data/inbox/, and the running server files them.

Nothing is sent anywhere; the files are written straight into this folder on the Mac.
A file `data/inbox/<name>.json` holds {"records": [ ... ]}. Each record is one of:
  {"kind": "receipts", "fields": {...}, "add_budget": true}     a record for a collection in store.KINDS
  {"table": "spending", "date": "2026-10-11", "amount": 4.5, "category": "eating out", "note": "Coffee"}
  {"table": "income", "month": "2026-10", "date": "2026-10-11", "amount": 100, "source": "sold", "note": ""}
  {"table": "bills", "month": "2026-11", "name": "Rent", "amount": 500}
  {"table": "work_days", "user_id": 1, "day": "2026-10-16", "kind": "work", "start": "07:00", "end": "15:00", "break": 0}
                                                               an Agenda day (kind work/holiday/sick/public); an existing day is kept
  {"op": "update", "id": 12, "fields": {...}}                  merges fields into an existing record
  {"op": "to_wishlist", "id": 12, "fields": {"who": "Sam"}}  copies a wanted gear/tech item to the Wishlist
  {"op": "expedition", "fields": {"name": ...}}  creates an expedition (with "id": updates one; "photo": {"url": ...} sets the banner)
  {"op": "delete", "id": 12}  or  {"op": "delete", "table": "spending", "id": 7}
A field may name a file instead of a value: {"photo": {"file": "x.jpg"}} reads data/inbox/files/x.jpg into media.
When done the file moves to data/inbox/done/ and `<name>.result.json` next to it says what was made (ids) or what failed.
The database is backed up once a day, before the first import of that day.
Files ending in .part are skipped, so a writer can write `x.json.part` and rename it when complete.
"""
import json
import threading
import time
import traceback
from datetime import date, datetime

from . import budget as B
from . import store as S
from .db import DATA_DIR, backup, connect

INBOX = DATA_DIR / "inbox"
DONE = INBOX / "done"
FILES = INBOX / "files"
POLL = 5  # seconds


def _one_file(v):
    """{"file": name in data/inbox/files} or {"url": photo link} -> media name, or None."""
    if isinstance(v, dict) and v.get("url"):
        from .links import save_photos
        got = save_photos([v["url"]], 1)
        return got[0] if got else None
    if isinstance(v, dict) and "file" in v:
        src = FILES / str(v["file"]).replace("/", "")
        if src.is_file():
            name = S.save_file(src.read_bytes(), src.name)
            src.rename(DONE / src.name)
            return name
    return None


def _files(fields):
    """Photos given as files or links become media names; "photos" (extra photos) is a list of them."""
    if isinstance(fields.get("items"), list):  # a project's parts list rows, each with its own photo
        for r in fields["items"]:
            if isinstance(r, dict) and isinstance(r.get("photo"), dict):
                name = _one_file(r["photo"])
                if name:
                    r["photo"] = name
                else:
                    r.pop("photo")
    if isinstance(fields.get("photos"), list):
        fields["photos"] = [n for n in (_one_file(v) if isinstance(v, dict) else v for v in fields["photos"]) if n]
    for k, v in list(fields.items()):
        if isinstance(v, dict) and ("url" in v or "file" in v) and k != "buy":
            name = _one_file(v)
            if name:
                fields[k] = name
            else:
                fields.pop(k)
    return fields


def _spending(conn, rec):
    cat = rec.get("category") if rec.get("category") in B.CATEGORIES else "other"
    d = rec.get("date") or date.today().isoformat()
    return conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                        (d, B.parse_amount(rec["amount"]), cat, str(rec.get("note") or ""))).lastrowid


def apply(conn, rec):
    op = rec.get("op", "add")
    if op == "delete":
        if rec.get("table") in ("spending", "income", "bills", "debts", "work_days"):
            conn.execute(f"DELETE FROM {rec['table']} WHERE id=?", (int(rec["id"]),))
            conn.commit()
            return {"deleted": rec["table"], "id": rec["id"]}
        item = S.delete(conn, int(rec["id"]))
        return {"deleted": item["kind"] if item else None, "id": rec["id"]}
    if op == "lookup":  # reads a product page from the Mac (the cloud can't reach some shops) and reports what it found
        import re
        from .links import fetch, lookup
        p, note = lookup(rec["url"])
        try:
            raw = fetch(rec["url"], accept="text/html")[0].decode("utf-8", "replace")
            imgs = sorted(set(re.findall(r'https?://[^"\'\s<>]+?\.(?:jpe?g|png|webp)', raw)))
        except Exception as err:
            raw, imgs = "", [str(err)]
        return {"product": p, "note": note, "images": imgs[:200], "text": re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", raw))[:20000]}
    if op == "to_wishlist":  # a wanted gear/tech item copied to the Wishlist (like its Add to wishlist button), then fields set on the wish
        from .pages import add_to_wishlist, data_of
        wid, _new = add_to_wishlist(conn, int(rec["id"]))
        if not wid:
            raise ValueError(f"no gear or tech record {rec['id']}")
        wish = S.get(conn, wid)
        S.update(conn, wid, dict(data_of(wish), **(rec.get("fields") or {})))
        return {"wishlist": wid, "from": rec["id"]}
    if op == "expedition":  # a new expedition (Adventure > Expeditions) from the fields its New expedition form takes
        from . import expeditions as EX
        EX.init(conn)
        fields = dict(rec.get("fields") or {})
        if isinstance(fields.get("photo"), dict) and fields["photo"].get("url"):  # banner photo from a link
            from .links import save_photos
            got = save_photos([fields["photo"]["url"]], limit=1)
            if not got:
                raise ValueError("banner photo could not be downloaded")
            fields["photo"] = got[0]
        if rec.get("id"):  # update an existing expedition
            t = EX.get_trip(conn, int(rec["id"]))
            if not t:
                raise ValueError(f"no expedition {rec['id']}")
            t.update(fields)
            EX.save_trip(conn, t)
            return {"expedition": t["id"], "updated": sorted(fields)}
        return {"expedition": EX.create_trip(conn, fields)}
    if op == "update" and rec.get("table") == "owed":  # friends and family: {"op":"update","table":"owed","id":1,"owed_now":1654}
        row = conn.execute("""SELECT o.base, COALESCE(SUM(s.amount), 0) AS paid FROM owed o LEFT JOIN owed_payments p ON p.owed_id=o.id
                LEFT JOIN spending s ON s.id=p.spending_id WHERE o.id=? GROUP BY o.id""", (int(rec["id"]),)).fetchone()
        if not row:
            raise ValueError(f"no owed {rec['id']}")
        conn.execute("UPDATE owed SET base=? WHERE id=?", (round(B.parse_amount(rec["owed_now"]) + row["paid"], 2), int(rec["id"])))
        conn.commit()
        return {"updated": "owed", "id": rec["id"], "owed_now": rec["owed_now"]}
    if op == "update" and rec.get("table") == "debts":  # fix a loan or credit: total, months, start_month, paid_before, name
        f = {k: v for k, v in (rec.get("fields") or {}).items() if k in ("name", "kind", "total", "months", "start_month", "paid_before")}
        if not f or not conn.execute("SELECT 1 FROM debts WHERE id=?", (int(rec["id"]),)).fetchone():
            raise ValueError(f"no debt {rec['id']} or nothing to change")
        conn.execute("UPDATE debts SET " + ", ".join(f"{k}=?" for k in f) + " WHERE id=?", (*f.values(), int(rec["id"])))
        conn.commit()
        return {"updated": "debts", "id": rec["id"], "fields": sorted(f)}
    if op == "update":
        item = S.get(conn, int(rec["id"]))
        if not item:
            raise ValueError(f"no record {rec['id']}")
        kind = item["kind"]
        keep = {k: v for k, v in item.items() if k not in ("id", "kind", "created_at", "updated_at")}
        given = _files(dict(rec.get("fields") or {}))
        merged = dict(keep, **S.clean(kind, given))
        if "photos" in given:
            merged["photos"] = given["photos"]
        if "items" in given and kind == "projects":
            merged["items"] = given["items"]
        if "banner_pos" in given and kind == "projects":
            merged["banner_pos"] = given["banner_pos"]
        if "albums" in given and kind == "projects":
            merged["albums"] = given["albums"]
        for k in ("spending_id", "step_info", "kit"):
            if k in keep and k not in merged:
                merged[k] = keep[k]
        S.update(conn, item["id"], merged)
        return {"updated": kind, "id": item["id"]}
    if rec.get("table") == "work_days":
        from . import agenda as AG
        AG.init(conn)
        kind = rec.get("kind") if rec.get("kind") in AG.KINDS else "work"
        day = date.fromisoformat(rec["day"]).isoformat()
        start = AG.valid_time(rec.get("start")) if kind == "work" else None
        end = AG.valid_time(rec.get("end")) if kind == "work" else None
        cur = conn.execute("INSERT OR IGNORE INTO work_days(user_id, day, kind, start_at, end_at, break_min, note) VALUES (?,?,?,?,?,?,?)",
                           (int(rec["user_id"]), day, kind, start, end, int(rec.get("break", AG.DEFAULT_BREAK)), str(rec.get("note") or "")))
        conn.commit()
        return {"table": "work_days", "day": day, "id": cur.lastrowid if cur.rowcount else None, "skipped": not cur.rowcount}
    if rec.get("table") == "spending":
        sid = _spending(conn, rec)
        conn.commit()
        return {"table": "spending", "id": sid}
    if rec.get("table") == "debts":  # {"table": "debts", "name": "ESN", "kind": "credit", "total": 344.64, "months": 3, "start_month": "2026-11"}
        did = conn.execute("INSERT INTO debts(name, kind, total, months, start_month, paid_before) VALUES (?,?,?,?,?,?)",
                           (str(rec["name"]), rec.get("kind") or "credit", B.parse_amount(rec["total"]), int(rec["months"]),
                            rec["start_month"], int(rec.get("paid_before") or 0))).lastrowid
        conn.commit()
        return {"table": "debts", "id": did}
    if rec.get("table") == "bills":  # a monthly bill: {"table": "bills", "month": "2026-11", "name": "Rent", "amount": 500}
        bid = conn.execute("INSERT INTO bills(month, name, amount) VALUES (?,?,?)",
                           (rec["month"], str(rec["name"]), B.parse_amount(rec["amount"]))).lastrowid
        conn.commit()
        return {"table": "bills", "id": bid}
    if rec.get("table") == "income":
        d = rec.get("date") or date.today().isoformat()
        month = rec.get("month") or B.period_key(date.fromisoformat(d), B.START_DAY)
        src = rec.get("source") if rec.get("source") in B.INCOME_SOURCES else "other"
        iid = conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                           (month, d, B.parse_amount(rec["amount"]), src, str(rec.get("note") or ""))).lastrowid
        conn.commit()
        return {"table": "income", "id": iid}
    kind = rec["kind"]
    if kind not in S.KINDS:
        raise ValueError(f"unknown kind {kind}")
    raw = _files(dict(rec.get("fields") or {}))
    fields = S.clean(kind, raw)
    if raw.get("photos"):
        fields["photos"] = raw["photos"]
    if kind == "gear" and raw.get("kit"):
        fields["kit"] = str(raw["kit"]).strip()
    if kind == "groceries" and not fields.get("category"):
        fields["category"] = S.guess_grocery_category(fields.get("name", ""))
    out = {"kind": kind}
    if kind == "receipts" and rec.get("add_budget") and fields.get("total"):
        fields["spending_id"] = out["spending_id"] = _spending(conn, {
            "date": fields.get("date"), "amount": fields["total"],
            "category": fields.get("category"), "note": fields.get("merchant", "Receipt")})
    out["id"] = S.create(conn, kind, fields)
    return out


def run_once(conn):
    files = sorted(INBOX.glob("*.json"))
    if not files:
        return
    DONE.mkdir(parents=True, exist_ok=True)
    stamp = DATA_DIR / "backups" / f".drop-backup-{date.today()}"
    if not stamp.exists():
        backup(conn, "before-drop")
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text("")
    for f in files:
        result = {"file": f.name, "at": datetime.now().isoformat(timespec="seconds"), "done": [], "failed": []}
        try:
            records = json.loads(f.read_text(encoding="utf-8"))
            records = records.get("records", [records]) if isinstance(records, dict) else records
            for i, rec in enumerate(records):
                try:
                    result["done"].append(apply(conn, rec))
                except Exception as err:
                    conn.rollback()
                    result["failed"].append({"index": i, "error": f"{type(err).__name__}: {err}"})
        except Exception as err:
            result["failed"].append({"error": f"{type(err).__name__}: {err}"})
        (DONE / (f.stem + ".result.json")).write_text(json.dumps(result, indent=1), encoding="utf-8")
        f.rename(DONE / f.name)


def _loop():
    while True:
        try:
            if INBOX.is_dir() and any(INBOX.glob("*.json")):
                conn = connect()
                try:
                    run_once(conn)
                finally:
                    conn.close()
        except Exception:
            traceback.print_exc()
        time.sleep(POLL)


def start():
    INBOX.mkdir(parents=True, exist_ok=True)
    FILES.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_loop, daemon=True, name="drop-inbox").start()
