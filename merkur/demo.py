"""Demo data: a complete MERKUR filled with made-up people and records, for screenshots and the public demo.

    MERKUR_DATA=demo-data python3 -m merkur.demo [--reset]

Two fake users share everything: alex (owner) and sam, password "merkur-demo". Dates are relative to
today, so the budget, agenda and to-dos always look current. Nothing here is real: names, prices,
places and notes are invented. It refuses to touch the normal data/ folder.
"""
import json
import re
import shutil
import sys
import unicodedata
from datetime import date, timedelta

from . import auth as A
from . import bar
from . import budget as B
from . import db
from . import expeditions as X
from . import store as S
from .agenda import SCHEMA as AGENDA_SCHEMA

PASSWORD = "merkur-demo"
ART = db.ROOT / "demo" / "media"
PEOPLE = [("alex", "Alex Moreira", "alex@example.com"), ("sam", "Sam Duarte", "sam@example.com")]


def guard():
    if db.DATA_DIR.resolve() == (db.ROOT / "data").resolve():
        sys.exit("Refusing to write demo data into data/. Run with MERKUR_DATA=demo-data.")


def buy(store, price, url="https://example.com/shop"):
    return [{"url": url, "store": store, "price": price}]


def users(conn):
    A.init(conn)
    for username, full, email in PEOPLE:
        A.create_user(conn, username, PASSWORD)
        uid = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()[0]
        A.save_profile(conn, uid, {"full_name": full, "email": email, "city": "Lisbon", "country": "Portugal"})


def money(conn, today):
    key = B.period_key(today, B.START_DAY)
    prev = B.period_key(B.period(key, B.START_DAY)[0] - timedelta(days=1), B.START_DAY)
    for m in (prev, key):
        start, _end = B.period(m, B.START_DAY)
        conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                     (m, start.isoformat(), 1650, "salary", "Monthly salary"))
        for name, amount in [("Rent", 620), ("Phone + internet", 45), ("Gym", 32), ("Streaming", 13.99), ("Car insurance", 38)]:
            conn.execute("INSERT INTO bills(month, name, amount) VALUES (?,?,?)", (m, name, amount))
        conn.execute("INSERT OR IGNORE INTO months_started(month) VALUES (?)", (m,))
    conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                 (key, (today - timedelta(days=3)).isoformat(), 85, "sold", "Old bike rack on the marketplace"))
    spend = [("groceries", 46.20, "Weekly shop"), ("transport", 55.00, "Fuel"), ("eating out", 18.50, "Pizza night"),
             ("home", 23.90, "Light bulbs + hooks"), ("fun", 12.00, "Cinema"), ("groceries", 31.75, "Market: fruit and fish"),
             ("health", 9.40, "Pharmacy"), ("tech", 29.99, "USB-C hub"), ("eating out", 7.80, "Coffee and pastries"),
             ("groceries", 52.10, "Weekly shop"), ("transport", 3.10, "Metro"), ("other", 15.00, "Birthday card + gift wrap")]
    start, _end = B.period(key, B.START_DAY)
    days = max(1, (today - start).days + 1)
    for i, (cat, amount, note) in enumerate(spend):
        d = start + timedelta(days=round(i * (days - 1) / max(1, len(spend) - 1)))
        if d <= today:
            conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)", (d.isoformat(), amount, cat, note))
    pstart, _ = B.period(prev, B.START_DAY)
    for i, (cat, amount, note) in enumerate(spend * 2):
        d = pstart + timedelta(days=i)
        conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)", (d.isoformat(), amount, cat, note))
    first = date(today.year - 1, today.month, 1)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(debts)")]
    for name, kind, total, months in [("Car loan", "loan", 7200, 60), ("Laptop (0% instalments)", "credit", 1199, 12)]:
        if "paid_before" in cols:
            conn.execute("INSERT INTO debts(name, kind, total, months, start_month, paid_before) VALUES (?,?,?,?,?,0)",
                         (name, kind, total, months, f"{first.year:04d}-{first.month:02d}"))
        else:
            conn.execute("INSERT INTO debts(name, kind, total, months, start_month) VALUES (?,?,?,?,?)",
                         (name, kind, total, months, f"{first.year:04d}-{first.month:02d}"))
    cur = conn.execute("INSERT INTO owed(name, base) VALUES (?,?)", ("Rita (concert tickets)", 120))
    sid = conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                       ((today - timedelta(days=2)).isoformat(), 40, "paying back", "Rita: first part")).lastrowid
    conn.execute("INSERT INTO owed_payments(owed_id, spending_id) VALUES (?,?)", (cur.lastrowid, sid))
    conn.commit()


def agenda(conn, today):
    conn.executescript(AGENDA_SCHEMA)
    for uid, (start, end) in ((1, ("09:00", "17:30")), (2, ("14:00", "22:00"))):
        d = today - timedelta(days=today.weekday() + 7 * 9)  # a Monday, ten weeks back: whole weeks only
        while d <= today + timedelta(days=21):
            if d.weekday() < 5:
                kind, s, e, note = "work", start, end, ""
                if d.weekday() == 4 and d.day % 3 == 0:
                    e = "19:00" if uid == 1 else "23:30"
                    note = "Stayed late: release day"
                if (today - d).days in range(28, 33) and uid == 2:
                    kind, s, e, note = "holiday", None, None, "Long weekend away"
                if d > today:
                    note = note or "Planned shift"
                if d == today:
                    e = None  # still at work
                conn.execute("INSERT OR IGNORE INTO work_days(user_id, day, kind, start_at, end_at, break_min, note) "
                             "VALUES (?,?,?,?,?,?,?)", (uid, d.isoformat(), kind, s, e, 30, note))
            d += timedelta(days=1)
    conn.commit()


def items(conn, today):
    iso = lambda n: (today + timedelta(days=n)).isoformat()
    add = lambda kind, **f: S.create(conn, kind, S.clean(kind, f))

    for t, due, pr, area, done in [
        ("Book car service", iso(4), "high", "car", False), ("Renew passport", iso(20), "high", "admin", False),
        ("Fix the dripping kitchen tap", iso(2), "normal", "home", False), ("Call grandma", iso(0), "normal", "family", False),
        ("Back up the laptop", iso(-1), "normal", "tech", False), ("Return the hiking poles to Rita", iso(6), "low", "", False),
        ("Pay the electricity bill", iso(-3), "high", "home", True), ("Order new running shoes", iso(-5), "low", "", True)]:
        add("todo", title=t, due=due, priority=pr, area=area, done=done)

    for name, qty in [("Bananas", "6"), ("Chicken breast", "1 kg"), ("Greek yoghurt", "4"), ("Sourdough bread", "1"),
                      ("Olive oil", "1 l"), ("Coffee beans", "500 g"), ("Dish soap", "1"), ("Toothpaste", "2"), ("Frozen peas", "1 bag")]:
        add("groceries", name=name, qty=qty, category=S.guess_grocery_category(name), bought=name in ("Olive oil",))

    add("notes", title="Ideas for the balcony", body="Herb box (basil, mint, rosemary)\nFold-down table\nSolar string lights",
        category="idea", tags="home", pinned=True)
    add("notes", title="Wi-Fi for guests", body="Network: Guest-Demo\nPassword is on the fridge.", category="reference", tags="home")
    add("notes", title="Weekend in Porto", body="Train at 08:39. Walk the Ribeira, francesinha for lunch, port cellars after.",
        category="journal", tags="travel")

    for name, price, desire, store, cat, status, who in [
        ("Noise-cancelling headphones", 299, 8, "Tech Store", "tech", "waiting for sale", "Alex"),
        ("Cast-iron pan 28 cm", 54.9, 7, "Kitchen Shop", "home", "wanted", ""),
        ("Rain jacket", 129, 6, "Outdoor Shop", "clothes", "wanted", "Sam"),
        ("Mechanical keyboard (75%)", 139, 9, "Tech Store", "tech", "wanted", "Alex"),
        ("Pottery class for two", 80, 7, "Studio Barro", "hobby", "wanted", "Sam"),
        ("E-reader", 149, 5, "Book Store", "books", "bought", "Sam")]:
        add("wishlist", name=name, url="https://example.com/product", price=price, desire=desire, store=store,
            category=cat, status=status, who=who, note="")

    for name, typ, cat, maker, model, price, cond, loc in [
        ("Laptop", "regular tech", "Computers", "Apple", "MacBook Air M2", 1199, "good", "Desk"),
        ("Phone", "regular tech", "Phones", "Google", "Pixel 8", 699, "good", "Pocket"),
        ("Router", "network gear", "Network", "TP-Link", "Archer AX55", 89, "good", "Hallway"),
        ("Mini PC (home server)", "network gear", "Servers", "Lenovo", "ThinkCentre M720q", 140, "good", "TV cabinet"),
        ("Monitor 27\"", "regular tech", "Displays", "Dell", "S2722QC", 279, "new", "Desk")]:
        extra = {"ip": "192.168.1.%d" % (1 if cat == "Network" else 20), "mac": "00:00:5E:00:53:%02X" % len(name)} if typ == "network gear" else {}
        add("inventory", name=name, type=typ, status="have", category=cat, maker=maker, model=model,
            bought_on=iso(-400 + len(name) * 9), price=price, condition=cond, location=loc, **extra)
    add("inventory", name="NAS (2-bay)", type="network gear", status="want", category="Servers", maker="Synology",
        model="DS224+", buy=buy("Tech Store", 329))

    add("recipes", title="Lemon garlic chicken traybake", servings=4, minutes=50, cuisine="Mediterranean", tags="weeknight, oven",
        ingredients="800 g chicken thighs\n600 g baby potatoes\n1 lemon\n6 garlic cloves\n2 tbsp olive oil\nfresh thyme",
        steps="Heat the oven to 210 °C.\nToss everything in a tray with oil, salt and pepper.\nRoast 40 min, turning once.")
    add("recipes", title="Five-minute shakshuka", servings=2, minutes=20, cuisine="Middle Eastern", tags="eggs, quick",
        ingredients="400 g chopped tomatoes\n4 eggs\n1 onion\n1 tsp cumin\n1 tsp paprika",
        steps="Soften the onion.\nAdd spices and tomatoes, simmer 8 min.\nCrack in the eggs, cover until set.")
    add("desserts", title="Pastéis de nata (easy)", servings=12, minutes=45, oven="250 °C, 12 min", tags="portuguese",
        ingredients="1 sheet puff pastry\n250 ml milk\n150 g sugar\n3 egg yolks\n20 g flour\ncinnamon",
        steps="Roll the pastry and cut 12 discs.\nCook the custard until thick.\nFill and bake until spotted brown.")

    mon = [("Mountaineering helmet", "Helmets", "Petzl", 1, 89.9, 330, "have", "Alex"),
           ("Crampons (C2)", "Crampons", "Grivel", 1, 149, 980, "have", "Alex"),
           ("Ice axe 60 cm", "Axes", "Black Diamond", 1, 99, 450, "have", "Sam"),
           ("Harness", "Harnesses", "Edelrid", 2, 69, 380, "have", ""),
           ("Dynamic rope 60 m", "Ropes", "Beal", 1, 179, 3600, "want", ""),
           ("Headlamp 450 lm", "Lights", "Petzl", 2, 49.9, 85, "have", ""),
           ("Glacier glasses", "Eyewear", "Julbo", 1, 79, 30, "want", "Sam")]
    for name, cat, brand, qty, price, grams, status, who in mon:
        add("mountaineering", name=name, category=cat, brand=brand, qty=qty, price=price, weight=grams, status=status, who=who,
            description=f"{brand} {name.lower()}.", buy=buy("Outdoor Shop", price))
    for name, cat, brand, qty, price, grams, status, who in [
            ("2-person tent", "Shelter", "MSR", 1, 449, 1720, "have", ""), ("Sleeping bag -5 °C", "Sleep", "Deuter", 2, 189, 1250, "have", ""),
            ("Sleeping mat", "Sleep", "Therm-a-Rest", 2, 129, 410, "have", ""), ("Gas stove", "Kitchen", "Jetboil", 1, 139, 370, "have", ""),
            ("Water filter", "Water", "Katadyn", 1, 45, 85, "want", "")]:
        add("camping", name=name, category=cat, brand=brand, qty=qty, price=price, weight=grams, status=status, who=who,
            buy=buy("Outdoor Shop", price))
    for name, cat, brand, price, status, who in [("Snowboard 158", "Boards", "Burton", 429, "want", "Sam"),
                                                 ("Ski goggles", "Eyewear", "Smith", 99, "have", "Alex")]:
        add("snow", name=name, category=cat, brand=brand, qty=1, price=price, status=status, who=who, buy=buy("Snow Shop", price))
    for name, cat, brand, price in [("Pocket knife", "Tools", "Victorinox", 39), ("Power bank 10 000 mAh", "Power", "Anker", 29),
                                    ("Pen torch", "Lights", "Olight", 35), ("Key organiser", "Carry", "Orbitkey", 39)]:
        add("gear", name=name, kit="EDC", category=cat, brand=brand, qty=1, price=price, status="have", who="Alex")

    for isbn, name, author, status, cat, year, pages in [
            ("9780735211292", "Atomic Habits", "James Clear", "have", "Self-help", 2018, 320),
            ("9780547928227", "The Hobbit", "J. R. R. Tolkien", "have", "Fantasy", 1937, 300),
            ("9780062316097", "Sapiens", "Yuval Noah Harari", "want", "History", 2011, 464),
            ("9781982181284", "Project Hail Mary", "Andy Weir", "want", "Sci-fi", 2021, 496)]:
        add("books", isbn=isbn, name=name, author=author, status=status, category=cat, year=year, pages=pages)

    p1 = add("projects", name="Vespa PX restoration", status="in progress", category="Workshop", priority="high",
             description="Bring a 1984 Vespa PX 125 back to the road: engine refresh, wiring, new paint.",
             start=iso(-90), deadline=iso(120), budget=1800, spent=740, next="Order the wiring loom",
             notes="Engine runs. Brakes done. Waiting on paint booth slot.", tags="vespa, garage")
    p2 = add("projects", name="Home server", status="planning", category="Tech", priority="normal",
             description="Mini PC for backups, photos and a media server, reachable through a tunnel.",
             start=iso(-10), budget=400, spent=140, next="Pick the backup tool", tags="linux, self-hosted")
    add("projects", name="Balcony herb garden", status="idea", category="Home", priority="low",
        description="Three planters and a drip line.", budget=120, spent=0)
    for pid, rows in ((p1, [("Engine", "Piston kit 177 cc", 145.0, 1, "done"), ("Engine", "Gasket set", 28.0, 1, "done"),
                            ("Brakes", "Brake shoes front + rear", 32.0, 1, "done"), ("Electrics", "Wiring loom", 89.0, 1, "to buy"),
                            ("Body", "Paint (2K, red)", 260.0, 1, "to buy"), ("Body", "Rubber mat", 45.0, 1, "to buy")]),
                      (p2, [("Hardware", "Mini PC", 140.0, 1, "done"), ("Hardware", "2 TB SSD", 109.0, 1, "to buy"),
                            ("Hardware", "UPS", 79.0, 1, "to buy")])):
        it = S.get(conn, pid)
        data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
        data["items"] = [{"group": g, "name": n, "price": p, "qty": q, "status": st} for g, n, p, q, st in rows]
        S.update(conn, pid, data)

    for merchant, total, days, cat, lines in [("Continente", 46.2, -2, "groceries", "Bananas\nChicken\nYoghurt"),
                                              ("Galp", 55.0, -6, "transport", "Fuel 32 l")]:
        add("receipts", merchant=merchant, total=total, date=iso(days), category=cat, payment="card", items=lines, note="")
    conn.commit()


def cocktails(conn):
    bar.seed(conn)
    for name in ("white rum", "gin", "lime", "sugar syrup", "mint", "soda water", "angostura bitters"):
        conn.execute("INSERT INTO bar(name, have, custom) VALUES (?,1,0) ON CONFLICT(name) DO UPDATE SET have=1", (name,))
    conn.commit()


def trips(conn, today):
    gear = {r["data"] and json.loads(r["data"])["name"]: r["id"]
            for r in conn.execute("SELECT id, data FROM items WHERE kind IN ('mountaineering','camping')")}
    start = today + timedelta(days=45)
    rid = X.rid
    people = [{"id": rid(), "name": "Alex", "relation": "me", "experience": "Two alpine summits", "role": "Leader",
               "blood": "", "allergies": "", "emergency": "Sam", "age": 31, "height": 180, "weight": 78, "fitness": 4, "own_gear": False},
              {"id": rid(), "name": "Sam", "relation": "partner", "experience": "Hiking, first glacier", "role": "Navigation",
               "blood": "", "allergies": "", "emergency": "Alex", "age": 29, "height": 168, "weight": 60, "fitness": 3, "own_gear": False}]
    picks = [("Helmet", "Mountaineering helmet", "each"), ("Crampons", "Crampons (C2)", "each"), ("Axe", "Ice axe 60 cm", "each"),
             ("Harness", "Harness", "each"), ("Rope", "Dynamic rope 60 m", "shared"), ("Tent", "2-person tent", "shared"),
             ("Stove", "Gas stove", "shared"), ("Headlamp", "Headlamp 450 lm", "each")]
    trip = {
        "name": "Gran Paradiso (4061 m)", "region": "Graian Alps, Italy", "route": "Normal route from Pont via Rifugio Vittorio Emanuele",
        "start_point": "Pont, Valsavarenche", "altitude": 4061, "start_alt": 1960, "gain": 2100,
        "start": start.isoformat(), "end": (start + timedelta(days=4)).isoformat(), "status": "planned",
        "notes": "First 4000 m peak for Sam. Spare day kept for weather.",
        "people": people,
        "gear": [{"id": rid(), "cat": c, "item": gear.get(n), "who": ["Alex", "Sam"], "mode": m} for c, n, m in picks],
        "camps": [{"id": rid(), "name": "Pont campsite", "kind": "Campsite", "alt": 1960, "nights": 1, "notes": "", "lat": 45.5307, "lon": 7.2006},
                  {"id": rid(), "name": "Rifugio Vittorio Emanuele II", "kind": "Hut", "alt": 2732, "nights": 2, "notes": "Book half board",
                   "lat": 45.5139, "lon": 7.2361}],
        "days": [{"id": rid(), "date": (start + timedelta(days=i)).isoformat(), "stage": st, "title": t, "desc": "",
                  "sleep_alt": sa, "high_alt": ha, "camp": ""} for i, (st, t, sa, ha) in enumerate([
                      ("travel", "Drive to Pont", 1960, 1960), ("approach", "Hike to the hut", 2732, 2732),
                      ("summit", "Summit day", 2732, 4061), ("spare", "Spare weather day", 2732, 2900), ("descent", "Down and home", None, 2732)])],
        "budget": [{"id": rid(), "what": w, "amount": a} for w, a in [("Fuel + tolls", 180), ("Hut, 2 nights half board", 260),
                                                                      ("Campsite", 30), ("Food", 70)]],
        "emergency": [{"id": rid(), "what": "Mountain rescue (Italy)", "value": "112"}],
    }
    X.create_trip(conn, trip)
    X.create_trip(conn, {"name": "Serra da Estrela traverse", "region": "Portugal", "route": "Torre to Manteigas", "start_point": "Torre",
                         "altitude": 1993, "start_alt": 1993, "start": (today - timedelta(days=60)).isoformat(),
                         "end": (today - timedelta(days=59)).isoformat(), "status": "summit", "notes": "Windy, great views.",
                         "people": people, "gear": [], "camps": []})


def photo_name(kind, title):
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return kind + "-" + re.sub(r"[^a-z0-9]+", "-", t).strip("-") + ".jpg"


def photos(conn):
    """Pictures drawn for the demo (demo/media, made by demo/art.html): no shop photos, nothing copied."""
    S.MEDIA.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in conn.execute("SELECT id, kind, data FROM items").fetchall():
        d = json.loads(r["data"])
        title = d.get("title") or d.get("name") or ""
        src = ART / photo_name(r["kind"], title)
        if title and src.is_file():
            shutil.copyfile(src, S.MEDIA / src.name)
            d["photo"] = src.name
            conn.execute("UPDATE items SET data=? WHERE id=?", (json.dumps(d), r["id"]))
            n += 1
    conn.commit()
    return n


def build(reset=False):
    guard()
    if reset and db.DATA_DIR.exists():
        shutil.rmtree(db.DATA_DIR)
    if db.DB_PATH.exists():
        sys.exit(f"{db.DB_PATH} already exists. Use --reset to rebuild it.")
    from . import pages
    conn = db.connect()
    pages.init(conn)
    from . import passkey
    passkey.init(conn)
    X.init(conn)
    today = date.today()
    users(conn)
    money(conn, today)
    agenda(conn, today)
    items(conn, today)
    cocktails(conn)
    trips(conn, today)
    photos(conn)
    conn.close()
    return db.DB_PATH


if __name__ == "__main__":
    path = build(reset="--reset" in sys.argv)
    print(f"Demo data ready: {path}\nLog in as alex or sam, password {PASSWORD}")
