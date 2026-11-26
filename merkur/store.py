"""Records for the simple collections (notes, receipts, wishlist, inventory, recipes) and their files.

Each record is one row in `items`: its kind plus a JSON object of fields, so adding a field needs no new table.
"""
import json
import re
import uuid
from datetime import date

from .db import DATA_DIR

MEDIA = DATA_DIR / "media"

ITEMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    data        TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS items_kind ON items(kind);
"""

# field: (name, label, type, options)  type: text, area, money, date, select, int, url, check, photo, range,
#   steps (one step per line, plus an optional info line per step in step_info), tags (comma list, edited as chips),
#   category (free text, earlier ones offered), buy (where to buy: list of {url, store, price}, edited as rows),
#   isbn (text with a Look up button)
BELONGING_EXTRA = [
    ("ref", "Ref code", "text", None),
    ("serial", "Serial number", "text", None),
    ("description", "Description", "area", None),
    ("tags", "Tags", "tags", None),
    ("buy", "Where to buy", "buy", None),
    ("photo", "Photo", "photo", None),
]
GEAR_FIELDS = [
    ("status", "Status", "select", ["have", "want"]),
    ("who", "Whose", "who", None),  # empty = shared by both
    ("category", "Category", "category", None),
    ("brand", "Brand", "text", None),
    ("qty", "How many", "int", None),
    ("price", "Price €", "money", None),
    ("weight", "Weight (g)", "int", None),
] + BELONGING_EXTRA
KINDS = {
    "notes": {
        "label": "Notes", "one": "note", "title": "title",
        "fields": [
            ("title", "Title", "text", None),
            ("body", "Note", "area", None),
            ("category", "Type", "select", ["idea", "to-do", "journal", "reference"]),
            ("tags", "Tags", "text", None),
            ("pinned", "Pin to top", "check", None),
        ],
    },
    "receipts": {
        "label": "Receipts", "one": "receipt", "title": "merchant",
        "fields": [
            ("merchant", "Shop", "text", None),
            ("total", "Total €", "money", None),
            ("date", "Date", "date", None),
            ("category", "Category", "select", ["groceries", "eating out", "transport", "home", "tech", "fun", "health", "other"]),
            ("payment", "Paid with", "select", ["card", "cash", "transfer", "other"]),
            ("items", "Items (one per line)", "area", None),
            ("photo", "Photo", "photo", None),
            ("note", "Note", "text", None),
        ],
    },
    "wishlist": {
        "label": "Wishlist", "one": "wish", "title": "name",
        "fields": [
            ("name", "What", "text", None),
            ("url", "Product page", "url", None),
            ("price", "Price €", "money", None),
            ("desire", "How much I want it (1 to 10)", "range", None),
            ("store", "Store", "text", None),
            ("category", "Category", "select", ["tech", "home", "clothes", "hobby", "books", "other"]),
            ("status", "Status", "select", ["wanted", "waiting for sale", "bought", "dropped"]),
            ("photo", "Screenshot", "photo", None),
            ("who", "Whose wish", "who", None),
            ("note", "Note", "text", None),
        ],
    },
    "inventory": {
        "label": "Tech", "one": "device", "title": "name",
        "fields": [
            ("name", "Name", "text", None),
            ("type", "Type", "select", ["regular tech", "network gear"]),
            ("status", "Status", "select", ["have", "want"]),
            ("category", "Category", "category", None),
            ("maker", "Brand", "text", None),
            ("model", "Model", "text", None),
            ("bought_on", "Bought on", "date", None),
            ("price", "Price paid €", "money", None),
            ("condition", "Condition", "select", ["new", "good", "worn", "broken"]),
            ("location", "Where it is", "text", None),
            ("ip", "IP address (network gear)", "text", None),
            ("mac", "MAC address (network gear)", "text", None),
        ] + BELONGING_EXTRA,
    },
    "recipes": {
        "label": "Recipes", "one": "recipe", "title": "title",
        "fields": [
            ("title", "Recipe", "text", None),
            ("servings", "Servings", "int", None),
            ("minutes", "Total minutes", "int", None),
            ("ingredients", "Ingredients (one per line, amount first)", "area", None),
            ("steps", "Steps", "steps", None),
            ("cuisine", "Cuisine", "text", None),
            ("tags", "Tags", "tags", None),
            ("source", "Source link", "url", None),
            ("photo", "Photo", "photo", None),
        ],
    },
    "desserts": {
        "label": "Desserts", "one": "dessert", "title": "title",
        "fields": [
            ("title", "Dessert", "text", None),
            ("servings", "Servings", "int", None),
            ("minutes", "Total minutes", "int", None),
            ("ingredients", "Ingredients (one per line, amount first)", "area", None),
            ("steps", "Steps", "steps", None),
            ("oven", "Oven (°C and minutes)", "text", None),
            ("tags", "Tags", "tags", None),
            ("source", "Source link", "url", None),
            ("photo", "Photo", "photo", None),
        ],
    },
    "cocktails": {
        "label": "Cocktails", "one": "cocktail", "title": "title",
        "fields": [
            ("title", "Cocktail", "text", None),
            ("spirit", "Base spirit", "select", ["gin", "vodka", "rum", "tequila", "whisky", "brandy", "liqueur", "wine", "none", "other"]),
            ("ingredients", "Ingredients (one per line, amount first)", "area", None),
            ("steps", "Method", "steps", None),
            ("glass", "Glass", "text", None),
            ("garnish", "Garnish", "text", None),
            ("tags", "Tags", "tags", None),
            ("source", "Source link", "url", None),
            ("photo", "Photo", "photo", None),
        ],
    },
    "projects": {
        "label": "Projects", "one": "project", "title": "name",
        "fields": [
            # the basics, asked when a project is created
            ("name", "Project name", "text", None),
            ("description", "Description", "area", None),
            ("status", "Status", "select", ["idea", "planning", "in progress", "paused", "done"]),
            ("category", "Type (DIY, tech, home, ...)", "category", None),
            ("start", "Start date", "date", None),
            ("deadline", "Target date", "date", None),
            ("priority", "Priority", "select", ["normal", "high", "low"]),
            ("budget", "Budget €", "money", None),
            ("photo", "Banner photo", "photo", None),
            # the rest, filled in later on the project page
            ("next", "Next step", "text", None),
            ("spent", "Spent so far €", "money", None),
            ("parts", "Parts and materials (one per line)", "area", None),
            ("tools", "Tools needed (one per line)", "area", None),
            ("links", "Links (one per line)", "area", None),
            ("drive", "Drive folder link (for the photos)", "url", None),
            ("notes", "Notes and progress", "area", None),
            ("tags", "Tags", "tags", None),
        ],
    },
    "mountaineering": {
        "label": "Mountaineering Gear", "one": "mountaineering item", "title": "name",
        "fields": [("name", "Item", "text", None)] + GEAR_FIELDS,
    },
    "camping": {
        "label": "Camping Gear", "one": "camping item", "title": "name",
        "fields": [("name", "Item", "text", None)] + GEAR_FIELDS,
    },
    "snow": {
        "label": "Snow Gear", "one": "snow item", "title": "name",
        "fields": [("name", "Item", "text", None)] + GEAR_FIELDS,
    },
    "gear": {
        "label": "EDC (Every Day Carry)", "one": "EDC item", "title": "name",
        "fields": [("name", "Item", "text", None), ("kit", "List (EDC, ...)", "kit", None)] + GEAR_FIELDS,
    },
    "books": {
        "label": "Books", "one": "book", "title": "name",
        "fields": [
            ("isbn", "ISBN", "isbn", None),
            ("name", "Title", "text", None),
            ("author", "Author", "text", None),
            ("status", "Status", "select", ["have", "want"]),
            ("category", "Genre", "category", None),
            ("publisher", "Publisher", "text", None),
            ("year", "Year", "int", None),
            ("pages", "Pages", "int", None),
            ("price", "Price €", "money", None),
            ("description", "Description", "area", None),
            ("tags", "Tags", "tags", None),
            ("buy", "Where to buy", "buy", None),
            ("photo", "Cover", "photo", None),
        ],
    },
    "todo": {
        "label": "To Do", "one": "task", "title": "title",
        "fields": [
            ("title", "Task", "text", None),
            ("due", "Due", "date", None),
            ("priority", "Priority", "select", ["normal", "high", "low"]),
            ("area", "Area (home, work, ...)", "text", None),
            ("note", "Note", "area", None),
            ("done", "Done", "check", None),
        ],
    },
    "groceries": {
        "label": "Groceries", "one": "grocery item", "title": "name",
        "fields": [
            ("name", "Item", "text", None),
            ("category", "Category", "select", None),  # options filled in below
            ("qty", "How much", "text", None),
            ("note", "Note", "text", None),
            ("bought", "In the basket", "check", None),
        ],
    },
}
PROJECT_BASICS = ("name", "description", "status", "category", "start", "deadline", "priority", "budget", "photo")
GEAR_KINDS = ("mountaineering", "camping", "snow", "gear", "books")  # Have / Want to buy lists (books also look themselves up by ISBN, see books.py); "gear" (EDC) can hold several named lists
BELONGING_KINDS = GEAR_KINDS + ("inventory",)
DEFAULT_KITS = ["EDC"]
GROCERY_CATEGORIES = ["fruit & veg", "meat & fish", "dairy & eggs", "bakery", "pantry", "frozen",
                      "drinks", "snacks & sweets", "household", "personal care", "other"]
KINDS["groceries"]["fields"][1] = ("category", "Category", "select", GROCERY_CATEGORIES)
GROCERY_WORDS = {
    "fruit & veg": "apple banana orange lemon lime tomato potato onion garlic carrot lettuce salad pepper cucumber avocado fruit veg "
                   "maçã maca banana laranja limão limao tomate batata cebola alho cenoura alface pimento pepino fruta legumes espinafre courgette",
    "meat & fish": "chicken beef pork mince steak ham bacon sausage fish salmon tuna cod shrimp "
                   "frango vaca porco carne bife fiambre presunto chouriço salsicha peixe salmão salmao atum bacalhau camarão camarao peru",
    "dairy & eggs": "milk cheese butter yogurt yoghurt cream eggs egg leite queijo manteiga iogurte natas ovos ovo",
    "bakery": "bread baguette croissant rolls toast pão pao broa bolo tosta",
    "pantry": "rice pasta flour sugar salt oil olive vinegar beans lentils cereal oats sauce spice coffee tea honey "
              "arroz massa farinha açúcar acucar sal azeite óleo oleo vinagre feijão feijao grão grao cereais aveia molho café cafe chá cha mel",
    "frozen": "frozen ice pizza congelado congelados gelado",
    "drinks": "water juice soda beer wine cola água agua sumo cerveja vinho refrigerante",
    "snacks & sweets": "chocolate chips crisps biscuits cookies candy nuts bolachas chocolates gomas amendoins snacks",
    "household": "detergent soap sponge paper towels bin bags foil cleaner lixívia lixivia detergente esponja guardanapos papel sacos",
    "personal care": "shampoo toothpaste toothbrush deodorant razor gel champô champo pasta dentes escova desodorizante lâminas",
}


def guess_grocery_category(name):
    words = re.findall(r"\w+", str(name).lower())
    for cat, vocab in GROCERY_WORDS.items():
        vs = vocab.split()
        if any(w in vs or (len(w) > 3 and w.rstrip("s") in vs) for w in words):
            return cat
    return "other"


def init(conn):
    conn.executescript(ITEMS_SCHEMA)
    migrate_steps_and_tags(conn)
    migrate_gear_and_tech(conn)
    migrate_edc(conn)


def migrate_steps_and_tags(conn):
    """Kitchen recipes: tags into one tidy 'a, b, c' list and steps one per line (blank lines dropped). Safe to run every start."""
    for r in conn.execute("SELECT id, kind, data FROM items WHERE kind IN ('recipes', 'desserts', 'cocktails')").fetchall():
        d = json.loads(r[2])
        new = dict(d)
        if d.get("tags"):
            new["tags"] = ", ".join(split_tags(d["tags"])) or d["tags"]
        if d.get("steps"):
            new["steps"] = "\n".join(l.strip() for l in str(d["steps"]).splitlines() if l.strip())
        if new != d:
            conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(new), r[0]))
    conn.commit()


def migrate_gear_and_tech(conn):
    """Mountaineering and Camping lists became their own tabs; Inventory became tech only. Safe to run every start."""
    for r in conn.execute("SELECT id, data FROM items WHERE kind='gear'").fetchall():
        d = json.loads(r[1])
        kit = str(d.get("kit") or "").strip().lower()
        if kit in ("mountaineering", "camping"):
            d.pop("kit")
            conn.execute("UPDATE items SET kind=?, data=? WHERE id=?", (kit, json.dumps(d), r[0]))
    for r in conn.execute("SELECT id, data FROM items WHERE kind='inventory'").fetchall():
        d = json.loads(r[1])
        if d.get("type") in ("tech", None, ""):
            d["type"] = "regular tech"
            conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(d), r[0]))
    # one product link and a note became a list of places to buy and a description
    for r in conn.execute("SELECT id, data FROM items WHERE kind IN (%s)" % ",".join("?" * len(BELONGING_KINDS)), BELONGING_KINDS).fetchall():
        d = json.loads(r[1])
        if "url" in d or "note" in d:
            url, note = d.pop("url", None), d.pop("note", None)
            if url:
                d["buy"] = (d.get("buy") or []) + [{"url": url}]
            if note:
                d["description"] = (d.get("description", "") + "\n\n" + note).strip()
            conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(d), r[0]))
    conn.commit()


def migrate_edc(conn):
    """2026-10-12: Gym became EDC (Every Day Carry), and the two Base Camp bags moved there from Mountaineering.
    Safe to run every start."""
    for r in conn.execute("SELECT id, data FROM items WHERE kind='gear'").fetchall():
        d = json.loads(r[1])
        if str(d.get("kit") or "").strip().lower() in ("", "gym"):
            d["kit"] = "EDC"
            conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(d), r[0]))
    for r in conn.execute("SELECT id, data FROM items WHERE kind='mountaineering' AND id IN (90, 91)").fetchall():
        d = json.loads(r[1])
        if str(d.get("name", "")).lower().startswith(("base camp fuse box", "saco base camp 150l")):
            d["kit"] = "EDC"
            conn.execute("UPDATE items SET kind='gear', data=? WHERE id=?", (json.dumps(d), r[0]))
            for w in conn.execute("SELECT id, data FROM items WHERE kind='wishlist'").fetchall():
                wd = json.loads(w[1])
                if wd.get("source") == f"mountaineering:{r[0]}":
                    wd["source"] = f"gear:{r[0]}"
                    conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(wd), w[0]))
    conn.commit()


def parse_money(text):
    from .budget import parse_amount
    try:
        return parse_amount(text) if str(text).strip() else None
    except ValueError:
        return None


def split_tags(v):
    """'a, b; #c' or ['a', 'b'] -> ['a', 'b', 'c'], without repeats (case ignored)."""
    parts = v if isinstance(v, (list, tuple)) else re.split(r"[,;\n]", str(v or ""))
    out, seen = [], set()
    for t in parts:
        t = re.sub(r"\s+", " ", str(t)).strip().lstrip("#").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t[:40])
    return out


def clean_steps(raw, name):
    """Steps from the form's step rows (step + step_info lists) or from plain text; returns (text, infos)."""
    if raw.get("step_list") is not None:
        texts, infos = [], []
        given = raw.get("step_info_list") or []
        for i, t in enumerate(raw["step_list"]):
            t = re.sub(r"\s+", " ", str(t)).strip()
            info = re.sub(r"\s+", " ", str(given[i] if i < len(given) else "")).strip()
            if not t and info:
                t, info = info, ""
            if t:
                texts.append(t)
                infos.append(info)
        return "\n".join(texts), infos
    v = raw.get(name)
    if isinstance(v, (list, tuple)):
        v = "\n".join(str(x) for x in v)
    text = "\n".join(l.strip() for l in str(v or "").splitlines() if l.strip())
    infos = raw.get("step_info")
    if isinstance(infos, list):  # an item being re-cleaned keeps its info lines
        infos = [str(x or "") for x in infos][:len(text.splitlines())]
    else:
        infos = []
    return text, infos


def clean_buy(raw, name):
    """Places to buy from the form's rows (buy_url, buy_store, buy_price lists), a stored list, or a single url."""
    if raw.get("buy_url_list") is not None:
        cols = [raw.get(f"buy_{c}_list") or [] for c in ("url", "store", "price")]
        rows = [{"url": u, "store": st, "price": pr} for u, st, pr in zip(*[c + [""] * (len(cols[0]) - len(c)) for c in cols])]
    elif isinstance(raw.get(name), list):
        rows = [r if isinstance(r, dict) else {"url": r} for r in raw[name]]
    else:
        rows = [{"url": raw["url"]}] if raw.get("url") else []
    out = []
    for r in rows:
        url = str(r.get("url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url if "." in url and " " not in url else ""
        store = re.sub(r"\s+", " ", str(r.get("store") or "")).strip()[:60]
        price = r.get("price")
        price = price if isinstance(price, (int, float)) else parse_money(price or "")
        row = {k: v for k, v in (("url", url), ("store", store), ("price", price)) if v not in ("", None)}
        if row:
            out.append(row)
    return out


def clean(kind, raw):
    """Turn form or AI values into stored values; unknown fields are dropped."""
    out = {}
    for name, _label, typ, opts in KINDS[kind]["fields"]:
        if typ == "steps":
            text, infos = clean_steps(raw, name)
            if text:
                out[name] = text
                if any(infos):
                    out["step_info"] = infos
            continue
        if typ == "buy":
            rows = clean_buy(raw, name)
            if rows:
                out[name] = rows
            continue
        if typ == "tags":
            tags = split_tags(raw["tag_list"] if raw.get("tag_list") is not None else raw.get(name))
            if tags:
                out[name] = ", ".join(tags)
            continue
        v = raw.get(name)
        if typ == "check":
            out[name] = bool(v) and str(v).lower() not in ("0", "false", "no", "off")
            continue
        if v is None:
            continue
        v = str(v).strip() if not isinstance(v, (int, float)) else v
        if v == "":
            continue
        if typ == "money":
            v = v if isinstance(v, (int, float)) else parse_money(v)
        elif typ in ("int", "range"):
            try:
                v = int(float(str(v).replace(",", ".")))
            except ValueError:
                v = None
            if typ == "range" and v is not None:
                v = max(1, min(10, v))
        elif typ == "date":
            v = v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)) else None
        elif typ == "select":
            v = str(v).lower()
            if v not in opts:
                v = None
        elif typ == "url":
            v = v if str(v).startswith(("http://", "https://")) else None
        if v is not None:
            out[name] = v
    return out


def create(conn, kind, fields):
    cur = conn.execute("INSERT INTO items(kind, data) VALUES (?,?)", (kind, json.dumps(fields)))
    conn.commit()
    return cur.lastrowid


def update(conn, item_id, fields):
    conn.execute("UPDATE items SET data=?, updated_at=datetime('now') WHERE id=?", (json.dumps(fields), item_id))
    conn.commit()


def get(conn, item_id):
    r = conn.execute("SELECT id, kind, data, created_at, updated_at FROM items WHERE id=?", (item_id,)).fetchone()
    return as_dict(r) if r else None


def as_dict(r):
    d = json.loads(r["data"])
    d.update(id=r["id"], kind=r["kind"], created_at=r["created_at"], updated_at=r["updated_at"])
    return d


def list_kind(conn, kind):
    return [as_dict(r) for r in conn.execute(
        "SELECT id, kind, data, created_at, updated_at FROM items WHERE kind=? ORDER BY updated_at DESC, id DESC", (kind,))]


def delete(conn, item_id):
    item = get(conn, item_id)
    if not item:
        return None
    if item.get("spending_id"):
        conn.execute("DELETE FROM spending WHERE id=?", (item["spending_id"],))
    conn.execute("DELETE FROM items WHERE id=?", (item_id,))
    conn.commit()
    return item


def search(conn, q):
    like = "%" + q.replace("%", "") + "%"
    return [as_dict(r) for r in conn.execute(
        "SELECT id, kind, data, created_at, updated_at FROM items WHERE data LIKE ? ORDER BY updated_at DESC LIMIT 60", (like,))]


def save_file(data, filename):
    """Keep an uploaded file in data/media under a random name; returns that name."""
    ext = re.sub(r"[^a-z0-9]", "", filename.rsplit(".", 1)[-1].lower())[:5] if "." in filename else "bin"
    MEDIA.mkdir(parents=True, exist_ok=True)
    name = f"{date.today():%Y%m}-{uuid.uuid4().hex[:12]}.{ext or 'bin'}"
    (MEDIA / name).write_bytes(data)
    return name
