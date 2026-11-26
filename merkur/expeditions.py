"""Expeditions: planned and past mountain trips with their team, gear picked from the Adventure lists, a day plan,
camps with photos, a GPX map, budget, checklist and journal.

Each expedition is one row in `expeditions` holding a JSON object, like the items table, so new fields need no migration.
Lists inside it (people, gear, days, camps, photos, budget, checks, emergency) are rows with a short "id" each.
"""
import json
import math
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from urllib.parse import quote

from . import store as S
from .server import e, page

SCHEMA = """
CREATE TABLE IF NOT EXISTS expeditions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    data        TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

STATUSES = [("planned", "Planned"), ("summit", "Summit"), ("turned_back", "Turned back"), ("cancelled", "Cancelled")]
STAGES = [("travel", "Travel", "#64a8ff"), ("approach", "Approach", "#3dd68c"), ("acclimatise", "Acclimatise", "#b28cff"),
          ("summit", "Summit", "#e5484d"), ("spare", "Spare weather day", "#ffb224"), ("descent", "Descent", "#2fb7a4"),
          ("rest", "Rest", "#98989d")]
STAGE = {k: (l, c) for k, l, c in STAGES}
CAMP_KINDS = ["Base camp", "High camp", "Hut", "Bivouac", "Campsite", "Hotel"]
ALBUMS = [("approach", "Approach"), ("summit", "Summit"), ("descent", "Descent"), ("team", "Team"), ("other", "Other")]
GEAR_SOURCES = [("mountaineering", "Mountaineering"), ("camping", "Camping"), ("snow", "Snow"), ("gear", "EDC")]
FITNESS = [(1, "Starting out"), (2, "Fair"), (3, "Good"), (4, "Very good"), (5, "Athlete")]
DEFAULT_CHECKS = ["Book huts or campsites", "Mountain rescue insurance", "Passports and health cards",
                  "Leave the route plan with family", "Check weather and avalanche or glacier report", "Charge and test electronics"]
TABS = [("overview", "Overview"), ("team", "Team"), ("gear", "Gear"), ("plan", "Plan"), ("camps", "Camps & photos"),
        ("map", "Map"), ("budget", "Budget"), ("checklist", "Checklist"), ("journal", "Journal")]
AV_COLORS = ["#64a8ff", "#ff8fa3", "#ffd166", "#3dd68c", "#b28cff", "#ffb224", "#5ad1e6"]


def init(conn):
    conn.executescript(SCHEMA)


# ---------- storage ----------

def rid():
    return uuid.uuid4().hex[:8]


def get_trip(conn, tid):
    r = conn.execute("SELECT id, data FROM expeditions WHERE id=?", (tid,)).fetchone()
    if not r:
        return None
    d = json.loads(r["data"])
    d["id"] = r["id"]
    return d


def all_trips(conn):
    out = []
    for r in conn.execute("SELECT id, data FROM expeditions"):
        d = json.loads(r["data"])
        d["id"] = r["id"]
        out.append(d)
    return out


def save_trip(conn, t):
    data = {k: v for k, v in t.items() if k != "id"}
    conn.execute("UPDATE expeditions SET data=?, updated_at=datetime('now') WHERE id=?", (json.dumps(data), t["id"]))
    conn.commit()


def create_trip(conn, data):
    data.setdefault("checks", [{"id": rid(), "text": t, "done": False} for t in DEFAULT_CHECKS])
    cur = conn.execute("INSERT INTO expeditions(data) VALUES (?)", (json.dumps(data),))
    conn.commit()
    return cur.lastrowid


# ---------- small helpers ----------

def num(v, cast=float):
    try:
        return cast(float(str(v).replace(",", ".").replace(" ", "")))
    except (TypeError, ValueError):
        return None


def the_date(v):
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def metres(v):
    n = num(v, int)
    return f"{n:,}".replace(",", " ") + " m" if n is not None else ""


def euro(x):
    return f"{x:,.0f}".replace(",", " ") + " €"


def kg(grams):
    return f"{grams / 1000:.1f}".replace(".", ",") + " kg"


def dates_text(t):
    s, f = the_date(t.get("start")), the_date(t.get("end"))
    if s and f and s != f:
        if s.year == f.year and s.month == f.month:
            return f"{s.day} – {f.day} {f.strftime('%b %Y')}"
        return f"{s.strftime('%-d %b')} – {f.strftime('%-d %b %Y')}"
    return s.strftime("%-d %b %Y") if s else "No dates yet"


def trip_days(t):
    s, f = the_date(t.get("start")), the_date(t.get("end"))
    return (f - s).days + 1 if s and f and f >= s else None


def is_past(t, today):
    if t.get("status") in ("summit", "turned_back", "cancelled"):
        return True
    f = the_date(t.get("end")) or the_date(t.get("start"))
    return bool(f and f < today)


def url(t, tab="overview", anchor=""):
    return f"/expeditions/{t['id']}" + ("" if tab == "overview" else f"?tab={tab}") + (f"#{anchor}" if anchor else "")


def team(t):
    return t.get("people") or []


def names(t):
    return [p.get("name", "") for p in team(t)]


def avatar(name, i, size=30):
    letter = (name or "?").strip()[:1].upper() or "?"
    return (f'<span class="ex-av" style="background:{AV_COLORS[i % len(AV_COLORS)]};width:{size}px;height:{size}px;'
            f'font-size:{max(10, size * .42):.0f}px" title="{e(name)}">{e(letter)}</span>')


def avatars(t, size=30):
    return '<span class="ex-avs">' + "".join(avatar(n, i, size) for i, n in enumerate(names(t))) + "</span>"


def color_of(t, name):
    ns = names(t)
    return ns.index(name) if name in ns else len(ns)


def pill(text, cls="n"):
    return f'<span class="ex-pill {cls}">{e(text)}</span>'


def status_pill(t, today):
    st = t.get("status") or "planned"
    if st == "summit":
        return pill("Summit", "g")
    if st == "turned_back":
        return pill("Turned back", "r")
    if st == "cancelled":
        return pill("Cancelled", "n")
    s = the_date(t.get("start"))
    if s and s > today:
        d = (s - today).days
        return pill("Tomorrow" if d == 1 else f"In {d} days", "glass")
    return pill("Planned", "glass")


def hidden(t, **more):
    out = f'<input type="hidden" name="id" value="{t["id"]}">'
    for k, v in more.items():
        out += f'<input type="hidden" name="{k}" value="{e(str(v))}">'
    return out


def sel(name, options, current, extra=""):
    return (f'<select name="{name}"{extra}>' + "".join(
        f'<option value="{e(str(v))}"{" selected" if str(v) == str(current) else ""}>{e(str(l))}</option>' for v, l in options) + "</select>")


def btn(label, action, t, cls="ghost sm", confirm="", **more):
    c = f' onclick="return confirm(\'{e(confirm)}\')"' if confirm else ""
    return (f'<form method="post" action="/expeditions/{action}" class="ex-inline">{hidden(t, **more)}'
            f'<button class="ex-btn {cls}"{c}>{label}</button></form>')


# ---------- banner: a photo, or drawn mountains ----------

PALETTES = [("#0b1a2e", "#16324f", "#27507a", "#f7c59f"), ("#10221c", "#1e4237", "#2f6553", "#ffd38a"),
            ("#2a1420", "#4a2234", "#73354b", "#ffb38a"), ("#14141c", "#272838", "#3d3f57", "#c9d6ff"),
            ("#0f1e22", "#1d3a40", "#2c5a62", "#ffe0a8"), ("#16200f", "#2b3d1d", "#45602f", "#ffd27a")]


def mountains_svg(seed, w, h):
    sky, a, b, sun = PALETTES[seed % len(PALETTES)]
    s = [seed * 77 + 3]

    def rnd():
        s[0] = (s[0] * 9301 + 49297) % 233280
        return s[0] / 233280

    g = f"g{seed}x{w}"
    out = (f'<svg class="ex-mt" viewBox="0 0 {w} {h}" preserveAspectRatio="xMidYMid slice" aria-hidden="true">'
           f'<defs><linearGradient id="{g}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{sky}"/>'
           f'<stop offset="1" stop-color="{b}"/></linearGradient></defs><rect width="{w}" height="{h}" fill="url(#{g})"/>'
           f'<circle cx="{w * .72:.0f}" cy="{h * .32:.0f}" r="{h * .09:.0f}" fill="{sun}" opacity=".85"/>')
    for li, (c, base, amp, op) in enumerate([(b, .30, .5, .9), (a, .42, .7, .95), ("#05070a", .62, .9, 1)]):
        pk = w * .42 + li * w * .08
        pts, x = [f"M0 {h}"], 0.0
        while x <= w + 40:
            d = abs(x - pk) / w
            y = (h * (base + .08 * li) + h * .38 * min(1, d * 1.6)
                 - h * .32 * (1 - min(1, d * 2.2)) * (1.15 if li == 0 else .6) + (rnd() - .5) * h * .08 * amp)
            pts.append(f"L{x:.0f} {max(h * .08, y):.0f}")
            x += w / 28
        out += f'<path d="{" ".join(pts)} L{w} {h} Z" fill="{c}" opacity="{op}"/>'
    return out + "</svg>"


def banner_art(t, w, h):
    if t.get("photo"):
        y = num(t.get("banner_pos"), int)
        pos = f' style="object-position:50% {y}%"' if y is not None else ""
        return f'<img class="ex-mt" src="/media/{quote(t["photo"])}" alt=""{pos}>'
    return mountains_svg(t["id"], w, h)


# ---------- gear ----------

def gear_items(conn):
    """{item id: item} for everything in the Adventure lists."""
    out = {}
    for kind, label in GEAR_SOURCES:
        for it in S.list_kind(conn, kind):
            it["list"] = label
            out[it["id"]] = it
    return out


def category(it):
    return (it.get("category") or "").strip() or "Other"


def gear_rows(t, items):
    """Each gear pick with what it needs: how many, what it weighs, and whether it is owned, still to buy, or missing."""
    rows, ns = [], names(t)
    for r in t.get("gear") or []:
        it = items.get(r.get("item"))
        who = [n for n in r.get("who") or [] if n in ns]
        mode = r.get("mode") if r.get("mode") in ("shared", "each") else "shared"
        need = max(1, len(who)) if mode == "each" else 1
        if not it:
            state, cost = "missing", 0.0
        elif it.get("status") == "have":
            have = num(it.get("qty"), int) or 1
            state, cost = ("have", 0.0) if have >= need else ("buy", (num(it.get("price")) or 0) * (need - have))
        else:
            state, cost = "buy", (num(it.get("price")) or 0) * need
        grams = num(it.get("weight"), int) or 0 if it else 0
        carrier = r.get("carrier") if r.get("carrier") in who else (who[0] if who else "")
        rows.append(dict(r, it=it, who=who, mode=mode, need=need, state=state, cost=cost, grams=grams, carrier=carrier,
                         cat=r.get("cat") or (category(it) if it else "Other")))
    return rows


def pack_weights(t, rows):
    """Grams each person carries: an 'each' item weighs on everyone, a shared one on whoever carries it."""
    w = {n: 0 for n in names(t)}
    for r in rows:
        if not r["grams"]:
            continue
        if r["mode"] == "each":
            for n in r["who"]:
                w[n] = w.get(n, 0) + r["grams"]
        elif r["carrier"]:
            w[r["carrier"]] = w.get(r["carrier"], 0) + r["grams"]
    return w


def gaps(t, rows):
    """(person, category) still missing: picks with nothing chosen, and team members a category doesn't cover."""
    out = []
    for r in rows:
        if r["state"] == "missing":
            out += [(n, r["cat"]) for n in (r["who"] or ["Team"])]
    needs = [p["name"] for p in team(t) if not p.get("own_gear")]
    for cat in dict.fromkeys(r["cat"] for r in rows if r["state"] != "missing"):
        covered = set()
        for r in rows:
            if r["cat"] == cat:
                covered |= set(r["who"])
        out += [(n, cat) for n in needs if n not in covered and (n, cat) not in out]
    return out


def readiness(t, rows):
    checks = t.get("checks") or []
    total = len(rows) + len(checks)
    if not total:
        return 0
    done = sum(r["state"] == "have" for r in rows) + sum(bool(c.get("done")) for c in checks)
    return round(100 * done / total)


# ---------- GPX ----------

def read_gpx(name):
    """[(lat, lon, ele)] of the track (or route), and named waypoints [(name, lat, lon, ele)]."""
    try:
        root = ET.parse(str(S.MEDIA / name)).getroot()
    except (OSError, ET.ParseError):
        return [], []
    pts, wpts = [], []

    def tag(el):
        return el.tag.rsplit("}", 1)[-1]

    def ele(el):
        for c in el:
            if tag(c) == "ele":
                return num(c.text)
        return None

    for el in root.iter():
        t = tag(el)
        if t in ("trkpt", "rtept", "wpt"):
            lat, lon = num(el.get("lat")), num(el.get("lon"))
            if lat is None or lon is None:
                continue
            if t == "wpt":
                nm = next((c.text for c in el if tag(c) == "name"), "") or ""
                wpts.append((nm.strip(), lat, lon, ele(el)))
            else:
                pts.append((lat, lon, ele(el)))
    return pts, wpts


def track_stats(pts):
    dist, gain, last = 0.0, 0.0, None
    for i in range(1, len(pts)):
        (a1, o1, _), (a2, o2, _) = pts[i - 1], pts[i]
        p1, p2 = math.radians(a1), math.radians(a2)
        h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(o2 - o1) / 2) ** 2
        dist += 2 * 6371 * math.asin(min(1, math.sqrt(h)))
    for p in pts:  # ignore wiggles under 3 m so GPS noise doesn't add up
        if p[2] is None:
            continue
        if last is None or abs(p[2] - last) >= 3:
            if last is not None and p[2] > last:
                gain += p[2] - last
            last = p[2]
    eles = [p[2] for p in pts if p[2] is not None]
    return dist, gain, (max(eles) if eles else None)


def map_svg(t, pts, wpts):
    W, pad = 800, 40
    placed = []
    if len(pts) > 1500:
        step = len(pts) / 1500
        pts = [pts[int(i * step)] for i in range(1500)] + [pts[-1]]
    every = pts + [(w[1], w[2], w[3]) for w in wpts]
    camps = [c for c in t.get("camps") or [] if num(c.get("lat")) is not None and num(c.get("lon")) is not None]
    every += [(num(c["lat"]), num(c["lon"]), None) for c in camps]
    lat0, lat1 = min(p[0] for p in every), max(p[0] for p in every)
    lon0, lon1 = min(p[1] for p in every), max(p[1] for p in every)
    k = math.cos(math.radians((lat0 + lat1) / 2))
    sw, sh = max((lon1 - lon0) * k, 1e-6), max(lat1 - lat0, 1e-6)
    H = int(max(320, min(520, (W - 2 * pad) * sh / sw + 2 * pad)))
    sc = min((W - 2 * pad) / sw, (H - 2 * pad) / sh)
    ox, oy = (W - sw * sc) / 2, (H - sh * sc) / 2

    def xy(lat, lon):
        return ox + (lon - lon0) * k * sc, oy + (lat1 - lat) * sc

    out = f'<svg viewBox="0 0 {W} {H}" class="ex-map"><rect width="{W}" height="{H}" fill="#0f1612"/>'
    for i in range(1, 10):
        out += f'<line x1="{i * W / 10:.0f}" x2="{i * W / 10:.0f}" y1="0" y2="{H}" stroke="#18221c"/>'
    for i in range(1, 6):
        out += f'<line y1="{i * H / 6:.0f}" y2="{i * H / 6:.0f}" x1="0" x2="{W}" stroke="#18221c"/>'
    if pts:
        top = max(range(len(pts)), key=lambda i: pts[i][2] if pts[i][2] is not None else -1e9)
        line = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(p[0], p[1]) for p in pts))
        up = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(p[0], p[1]) for p in pts[:top + 1]))
        out += f'<polyline points="{line}" fill="none" stroke="#3dd68c" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round" opacity=".55"/>'
        out += f'<polyline points="{up}" fill="none" stroke="#3dd68c" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"/>'
        x, y = xy(*pts[0][:2])
        out += pin(x, y, "#f2f2f7", "Start", metres(pts[0][2]) if pts[0][2] is not None else "", placed=placed)
        if pts[top][2] is not None:
            x, y = xy(*pts[top][:2])
            placed.append((x, y))
            out += (f'<path d="M{x:.1f} {y - 14:.1f} L{x + 11:.1f} {y + 5:.1f} L{x - 11:.1f} {y + 5:.1f}Z" fill="#e5484d" stroke="#000" stroke-width="2"/>'
                    f'<text x="{x + 14:.1f}" y="{y - 4:.1f}" class="ex-mt1">{e(t.get("name") or "Summit")}</text>'
                    f'<text x="{x + 14:.1f}" y="{y + 12:.1f}" class="ex-mt2">{metres(pts[top][2])}</text>')
    for c in camps:
        x, y = xy(num(c["lat"]), num(c["lon"]))
        out += pin(x, y, "#3dd68c", c.get("name") or "Camp", metres(c.get("alt")), placed=placed)
    for nm, la, lo, el in wpts[:30]:
        x, y = xy(la, lo)
        out += pin(x, y, "#64a8ff", nm, metres(el) if el is not None else "", small=True, placed=placed)
    return out + "</svg>"


def pin(x, y, color, title, sub, small=False, placed=None):
    """A dot with its name; the label moves down when another label already sits there."""
    r = 5 if small else 7
    ty = y
    if placed is not None:
        while any(abs(px - x) < 170 and abs(py - ty) < 30 for px, py in placed):
            ty += 32
        placed.append((x, ty))
    lead = f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x + 10:.1f}" y2="{ty - 6:.1f}" stroke="#48484a"/>' if ty != y else ""
    return (lead + f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}" stroke="#000" stroke-width="2"/>'
            f'<text x="{x + 11:.1f}" y="{ty - 3:.1f}" class="ex-mt1{" s" if small else ""}">{e(title)}</text>'
            + (f'<text x="{x + 11:.1f}" y="{ty + 12:.1f}" class="ex-mt2">{e(sub)}</text>' if sub else ""))


def profile_svg(pts):
    eles = [(i, p[2]) for i, p in enumerate(pts) if p[2] is not None]
    if len(eles) < 2:
        return ""
    W, H = 800, 150
    lo, hi = min(v for _i, v in eles), max(v for _i, v in eles)
    hi = hi if hi > lo else lo + 1
    n = len(pts) - 1 or 1

    def xy(i, v):
        return 36 + i / n * (W - 46), 10 + (1 - (v - lo) / (hi - lo)) * (H - 30)

    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in eles))
    out = f'<svg viewBox="0 0 {W} {H}" class="ex-chart">'
    for v in (lo, (lo + hi) / 2, hi):
        _x, y = xy(0, v)
        out += f'<line x1="36" x2="{W - 10}" y1="{y:.1f}" y2="{y:.1f}" stroke="#2c2c2e"/><text x="0" y="{y + 4:.1f}" class="ex-ax">{v / 1000:.1f}k</text>'
    out += f'<polygon points="36,{H - 20} {line} {W - 10},{H - 20}" fill="rgba(61,214,140,.12)"/>'
    return out + f'<polyline points="{line}" fill="none" stroke="#3dd68c" stroke-width="2.5"/></svg>'


# ---------- page pieces ----------

def head_banner(t, today):
    s = the_date(t.get("start"))
    count = ""
    if s and s >= today and t.get("status", "planned") == "planned":
        d = (s - today).days
        count = f'<div class="ex-count"><b>{d}</b><span>{"day" if d == 1 else "days"} to go</span></div>'
    facts = [("Summit", metres(t.get("altitude"))), ("Dates", dates_text(t)), ("Start", ", ".join(x for x in (t.get("start_point") or "", metres(t.get("start_alt"))) if x)),
             ("Gain", metres(t.get("gain"))), ("Region", t.get("region") or "")]
    facts = "".join(f"<div>{k}<b>{e(v)}</b></div>" for k, v in facts if v)
    tag = " · ".join(x for x in (dict(STATUSES).get(t.get("status") or "planned"), t.get("route") or "") if x)
    return (f'<section class="ex-ban ex-tban">{banner_art(t, 1400, 380)}<div class="ex-shade"></div>'
            f'<div class="ex-top"><a class="ex-pill glass" href="/expeditions">‹ Expeditions</a>'
            f'<a class="ex-pill glass" href="{url(t, "edit")}">Edit</a></div>'
            f'<div class="ex-bot"><div><span class="ex-pill glass">● {e(tag)}</span><h1 class="ex-name">{e(t.get("name") or "Expedition")}</h1>'
            f'<div class="ex-facts">{facts}</div></div>{count}</div></section>')


def tabs(t, tab, rows):
    counts = {"team": len(team(t)), "gear": len(rows), "camps": len(t.get("camps") or []),
              "checklist": f'{sum(bool(c.get("done")) for c in t.get("checks") or [])}/{len(t.get("checks") or [])}'}
    out = ""
    for k, label in TABS:
        c = counts.get(k)
        out += (f'<a href="{url(t, k)}" class="{"on" if k == tab else ""}">{label}'
                + (f"<em>{c}</em>" if c not in (None, 0, "0/0") else "") + "</a>")
    return f'<nav class="ex-tabs">{out}</nav>'


def stat(label, big, sub, cls=""):
    return f'<div class="card"><p class="ex-lbl">{label}</p><div class="ex-big {cls}">{big}</div><p class="sub">{sub}</p></div>'


def ring(pct, size=92):
    c = 2 * math.pi * 40
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 96 96" class="ex-ring"><circle cx="48" cy="48" r="40" fill="none" stroke="#2c2c2e" stroke-width="9"/>'
            f'<circle cx="48" cy="48" r="40" fill="none" stroke="#3dd68c" stroke-width="9" stroke-linecap="round" stroke-dasharray="{c * pct / 100:.1f} {c:.1f}" transform="rotate(-90 48 48)"/>'
            f'<text x="48" y="54" text-anchor="middle" fill="#f2f2f7" font-size="19" font-weight="700">{pct}%</text></svg>')


def overview(conn, t, rows, today):
    g = gaps(t, rows)
    buy = sum(r["cost"] for r in rows)
    w = pack_weights(t, rows)
    pct = readiness(t, rows)
    open_checks = [c for c in t.get("checks") or [] if not c.get("done")]
    if not rows and not team(t):
        say, sub = "Just started", "Add the team, then pick gear for each category."
    elif g:
        say = f"{len(g)} {'thing' if len(g) == 1 else 'things'} missing"
        sub = ", ".join(f"{c} for {n}" for n, c in g[:3]) + (f" and {len(g) - 3} more." if len(g) > 3 else ".")
    else:
        say, sub = "Gear is covered", (f"{len(open_checks)} checklist items left." if open_checks else "Checklist done too.")
    heavy = max(w.items(), key=lambda kv: kv[1]) if w and max(w.values()) else None
    heavy_sub = ""
    if heavy:
        p = next((p for p in team(t) if p.get("name") == heavy[0]), {})
        bw = num(p.get("weight"))
        heavy_sub = e(heavy[0]) + (f" · {round(heavy[1] / 10 / bw)}% of body weight" if bw else "")
    cards = (f'<section class="ex-ready"><div class="card ex-wide"><p class="ex-lbl">Readiness</p><div class="ex-ringrow">{ring(pct)}'
             f'<div><div class="ex-say">{e(say)}</div><p class="sub">{e(sub)}</p></div></div></div>'
             + stat("Gear to buy", euro(buy) if buy else "0 €", f"{sum(r['state'] == 'buy' for r in rows)} picks not owned yet", "ex-amber" if buy else "")
             + stat("Team", str(len(team(t))), e(", ".join(names(t))) or "Nobody added yet")
             + stat("Heaviest pack", kg(heavy[1]) if heavy else "–", heavy_sub or "Add weights in your gear lists")
             + "</section>")
    days = sorted(t.get("days") or [], key=lambda d: d.get("date") or "")
    plan = (f'<div class="card"><p class="ex-lbl">Plan <a class="ex-r" href="{url(t, "plan")}">Open plan ›</a></p>'
            + (calendar(t) + day_list(t, days, edit=False) if days or t.get("start") else '<p class="sub">No dates yet.</p>') + "</div>")
    camps = t.get("camps") or []
    pics = t.get("photos") or []
    camp_card = (f'<div class="card"><p class="ex-lbl">Camps <a class="ex-r" href="{url(t, "camps")}">Camps & photos ›</a></p>'
                 + ("".join(f'<div class="ex-li"><span><b>{e(c.get("name"))}</b> <span class="ex-q">{e(c.get("kind") or "")}</span></span>'
                            f'<span class="ex-q">{metres(c.get("alt"))}{" · " + str(sum(p.get("album") == "camp:" + c["id"] for p in pics)) + " photos" if pics else ""}</span></div>'
                            for c in camps) or '<p class="sub">No camps yet.</p>') + "</div>")
    miss = ""
    if g:
        miss = (f'<div class="card"><p class="ex-lbl">Missing for this trip</p>'
                + "".join(f'<div class="ex-li"><span>{e(c)} for {e(n)}</span>{pill("None picked", "r")}</div>' for n, c in g[:8])
                + f'<a class="ex-btn red ex-full" href="{url(t, "gear")}">Sort out gear</a></div>')
    checks = (f'<div class="card ex-checks"><p class="ex-lbl">Checklist <a class="ex-r" href="{url(t, "checklist")}">All ›</a></p>'
              + "".join(check_row(t, c) for c in (open_checks[:5] or (t.get("checks") or [])[:3])) + "</div>")
    notes = f'<div class="card"><p class="ex-lbl">Notes</p><p class="ex-notes">{e(t["notes"])}</p></div>' if t.get("notes") else ""
    return cards + f'<section class="ex-two"><div class="ex-col">{plan}{notes}</div><div class="ex-col">{miss}{camp_card}{checks}{emergency_card(t)}</div></section>'


def person_card(t, i, p):
    fit = num(p.get("fitness"), int) or 0
    dots = "".join(f'<i class="{"f" if k < fit else ""}"></i>' for k in range(5))
    facts = [("Age", p.get("age")), ("Height · weight", " · ".join(x for x in (
        (str(p.get("height")) + " cm") if p.get("height") else "", (str(p.get("weight")) + " kg") if p.get("weight") else "") if x)),
             ("Fitness", f'<span class="ex-dots">{dots}</span>' if fit else ""), ("Experience", p.get("experience")),
             ("Role", p.get("role")), ("Blood type", p.get("blood")), ("Allergies, meds", p.get("allergies")),
             ("Emergency contact", p.get("emergency"))]
    dl = "".join(f"<dt>{k}</dt><dd>{v if k == 'Fitness' else e(str(v))}</dd>" for k, v in facts if v)
    badge = pill("Brings own gear", "n") if p.get("own_gear") else ""
    return (f'<div class="ex-person"><div class="ex-ph">{avatar(p.get("name"), i, 46)}<div><div class="ex-pn">{e(p.get("name"))}</div>'
            f'<div class="ex-q">{e(p.get("relation") or "")}</div></div>{badge}</div><dl>{dl}</dl>'
            f'<details class="ex-edit"><summary>Edit</summary>{person_form(t, p)}'
            f'{btn("Remove from team", "person_remove", t, "x", "Remove " + (p.get("name") or "") + " from this expedition?", row=p["id"])}</details></div>')


def person_form(t, p=None):
    p = p or {}
    act = "person_save" if p else "person_add"
    f = lambda n, l, typ="text", ph="": (f'<label>{l}<input type="{typ}" name="{n}" value="{e(str(p.get(n) or ""))}"'
                                         f'{" placeholder=" + chr(34) + ph + chr(34) if ph else ""}{" required" if n == "name" else ""}></label>')
    return (f'<form method="post" action="/expeditions/{act}" class="ex-form">{hidden(t, **({"row": p["id"]} if p else {}))}'
            + f("name", "Name") + f("relation", "Relation", ph="Partner, friend, brother…") + f("age", "Age", "number")
            + f("height", "Height (cm)", "number") + f("weight", "Weight (kg)", "number")
            + f'<label>Fitness{sel("fitness", [("", "–")] + FITNESS, p.get("fitness") or "")}</label>'
            + f("experience", "Experience", ph="2 summits, no glacier") + f("role", "Role", ph="Leader, rope lead…")
            + f("blood", "Blood type") + f("allergies", "Allergies, medication")
            + f'<label class="w2">Emergency contact<input name="emergency" value="{e(p.get("emergency") or "")}" placeholder="Name · phone"></label>'
            + f'<label class="ex-check w2"><input type="checkbox" name="own_gear"{" checked" if p.get("own_gear") else ""}> Brings own gear (not counted as missing)</label>'
            + f'<button class="w2">{"Save" if p else "Add to team"}</button></form>')


def team_tab(conn, t):
    from .pages import people
    ns = names(t)
    quick = "".join(btn(f"+ {e(n)}", "person_add", t, "ghost sm", name=n) for _i, n in people(conn) if n not in ns)
    cards = "".join(person_card(t, i, p) for i, p in enumerate(team(t)))
    return (f'<section class="card"><p class="ex-lbl">Team <span class="ex-r ex-row">{quick}</span></p>'
            f'<div class="ex-team">{cards}<details class="ex-person ex-addp"{"" if team(t) else " open"}><summary>+ Add a person</summary>{person_form(t)}</details></div></section>')


def item_label(it, cat_size):
    bits = [it.get("name") or "Item"]
    st = "owned" if it.get("status") == "have" else ("to buy " + euro(num(it.get("price")) or 0) if num(it.get("price")) else "to buy")
    bits.append(st)
    if it.get("who"):
        bits.append(it["who"])
    if num(it.get("qty"), int) and num(it.get("qty"), int) > 1:
        bits.append(f"×{num(it.get('qty'), int)}")
    bits.append(it.get("list", ""))
    return " · ".join(b for b in bits if b)


def gear_tab(conn, t, rows, q):
    items = gear_items(conn)
    by_cat = {}
    for it in items.values():
        by_cat.setdefault(category(it), []).append(it)
    flt = (q.get("show") or ["all"])[0]
    ns = names(t)
    chips = "".join(f'<a class="ex-chip{" on" if flt == k else ""}" href="{url(t, "gear")}&show={quote(k)}">{e(l)}</a>'
                    for k, l in [("all", "All")] + [(n, n) for n in ns] + [("missing", "Missing"), ("buy", "To buy")])
    groups = {}
    for r in rows:
        if flt == "missing" and r["state"] != "missing" or flt == "buy" and r["state"] != "buy" or flt in ns and flt not in r["who"]:
            continue
        groups.setdefault(r["cat"], []).append(r)
    body = ""
    for cat in sorted(groups, key=str.lower):
        opts = [("", "Nothing picked yet")] + [(it["id"], item_label(it, 0)) for it in sorted(by_cat.get(cat, []), key=lambda i: (i.get("status") != "have", i.get("name") or ""))]
        grams = sum(r["grams"] * (r["need"] if r["mode"] == "each" else 1) for r in groups[cat])
        body += f'<div class="ex-gcat"><span>{e(cat)}</span><span>{kg(grams) if grams else ""}</span></div>'
        for r in groups[cat]:
            if r.get("item") and r["it"] is None:
                opts_r = opts + [(r["item"], "Item no longer in your lists")]
            else:
                opts_r = opts
            whos = "".join(f'<label class="ex-whobox" title="{e(n)}"><input type="checkbox" name="who" value="{e(n)}"{" checked" if n in r["who"] else ""} onchange="this.form.submit()">'
                           f'{avatar(n, i, 26)}</label>' for i, n in enumerate(ns))
            carry = ""
            if r["mode"] == "shared" and len(r["who"]) > 1:
                carry = sel("carrier", [(n, "Carried by " + n) for n in r["who"]], r["carrier"], ' onchange="this.form.submit()" class="ex-small"')
            st = {"have": pill("Owned", "g"), "buy": pill("Buy · " + euro(r["cost"]) if r["cost"] else "To buy", "a"),
                  "missing": pill("Missing", "r")}[r["state"]]
            body += (f'<form method="post" action="/expeditions/gear_save" class="ex-grow{" miss" if r["state"] == "missing" else ""}">{hidden(t, row=r["id"])}'
                     f'{sel("item", opts_r, r.get("item") or "", " onchange=" + chr(34) + "this.form.submit()" + chr(34) + " class=" + chr(34) + "ex-pick" + chr(34))}'
                     f'<span class="ex-who">{whos}{sel("mode", [("shared", "One shared"), ("each", "One each")], r["mode"], " onchange=" + chr(34) + "this.form.submit()" + chr(34) + " class=" + chr(34) + "ex-small" + chr(34))}{carry}</span>'
                     f'<span class="ex-w">{(kg(r["grams"]) if r["grams"] >= 1000 else str(r["grams"]) + " g") if r["grams"] else "–"}</span>'
                     f'<span class="ex-st">{st}<button class="ex-xbtn" formaction="/expeditions/gear_remove" title="Remove this pick">×</button></span></form>')
    if not rows:
        body = '<p class="sub">No gear picked yet. Add a category below, or start from one of your lists.</p>'
    elif not groups:
        body = '<p class="sub">Nothing here with this filter.</p>'
    cats = sorted(by_cat, key=str.lower)
    who_add = "".join(f'<label class="ex-whobox"><input type="checkbox" name="who" value="{e(n)}" checked>{avatar(n, i, 26)}</label>' for i, n in enumerate(ns))
    add = (f'<form method="post" action="/expeditions/gear_add" class="ex-gadd">{hidden(t)}'
           f'<label>Category<input name="cat" list="ex-cats" required placeholder="Tent, Helmet, Crampons…"></label>'
           f'<datalist id="ex-cats">{"".join(f"<option value={chr(34)}{e(c)}{chr(34)}>" for c in cats)}</datalist>'
           f'<div class="ex-f">For<span class="ex-who">{who_add or "<span class=ex-q>Add the team first</span>"}</span></div>'
           f'<label>How{sel("mode", [("each", "One each"), ("shared", "One shared")], "each")}</label><button>Add</button></form>')
    fill = "".join(btn(f"Add everything from {label}", "gear_fill", t, "ghost sm", kind=kind) for kind, label in GEAR_SOURCES
                   if any(it.get("list") == label for it in items.values()))
    w = pack_weights(t, rows)
    top = max(w.values()) if w and max(w.values()) else 0
    packs = "".join(f'<div class="ex-pk"><div class="ex-pkt"><span>{avatar(n, i, 24)}{e(n)}</span><b>{kg(g)}</b></div>'
                    f'<div class="ex-bar"><u style="width:{100 * g / top if top else 0:.0f}%"></u></div></div>'
                    for i, (n, g) in enumerate(w.items()))
    g = gaps(t, rows)
    miss = "".join(f'<div class="ex-li"><span>{e(c)} for {e(n)}</span>'
                   + (btn("Add to list", "gear_want", t, "ghost sm", cat=c, person=n) if n != "Team" else "") + "</div>" for n, c in g)
    buy = [r for r in rows if r["state"] == "buy"]
    return (f'<section class="ex-two"><div class="card"><p class="ex-lbl">Gear · picked from your Adventure lists <span class="ex-r ex-row">{chips}</span></p>'
            f'{body}<p class="ex-lbl" style="margin-top:20px">Add a pick</p>{add}<div class="ex-row" style="margin-top:12px">{fill}</div>'
            f'<p class="ex-note">The dropdown lists every item with that category in Mountaineering, Camping and EDC. One shared covers everyone ticked (one tent for two); one each needs one per person.</p></div>'
            f'<div class="ex-col"><div class="card"><p class="ex-lbl">Pack weight</p><div class="ex-packs">{packs or "<p class=sub>Add the team first.</p>"}</div>'
            f'<p class="ex-note">Shared items count on whoever carries them. Weights come from the gear lists (g).</p></div>'
            + (f'<div class="card"><p class="ex-lbl">Missing or not covered</p>{miss}<p class="ex-note">Add to list puts a want item in Mountaineering for that person.</p></div>' if g else "")
            + (f'<div class="card"><p class="ex-lbl">Still to buy <span class="ex-r"><b>{euro(sum(r["cost"] for r in buy))}</b></span></p>'
               + "".join(f'<div class="ex-li"><span>{e(r["it"].get("name"))}</span><b>{euro(r["cost"]) if r["cost"] else "–"}</b></div>' for r in buy) + "</div>" if buy else "")
            + "</div></section>")


def calendar(t):
    days = {d.get("date"): d for d in t.get("days") or [] if d.get("date")}
    s, f = the_date(t.get("start")), the_date(t.get("end"))
    dates = sorted(the_date(k) for k in days if the_date(k))
    first = min([x for x in (s, dates[0] if dates else None) if x], default=None)
    last = max([x for x in (f, dates[-1] if dates else None, s) if x], default=None)
    if not first:
        return ""
    out = ""
    m = date(first.year, first.month, 1)
    while m <= last and len(out) < 40000:
        out += f'<div class="ex-calm">{m.strftime("%B %Y")}</div><div class="ex-cal">' + "".join(f'<div class="ex-dh">{d}</div>' for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))
        out += '<div class="ex-d o"></div>' * m.weekday()
        d = m
        while d.month == m.month:
            row = days.get(d.isoformat())
            in_trip = s and f and s <= d <= f
            stg = (row or {}).get("stage") or ""
            lab = (row or {}).get("title") or ""
            cls = ("st-" + stg if stg in STAGE else "trip" if (in_trip or row) else "")
            out += f'<div class="ex-d {cls}"><span>{d.day}</span>{f"<b>{e(lab)}</b>" if lab else ""}</div>'
            d += timedelta(days=1)
        out += "</div>"
        m = d
    legend = "".join(f'<span><i style="background:{c}"></i>{l}</span>' for k, l, c in STAGES if any(x.get("stage") == k for x in days.values()))
    return out + (f'<div class="ex-legend">{legend}</div>' if legend else "")


def altitude_svg(days):
    pts = [(d, num(d.get("sleep_alt"), int), num(d.get("high_alt"), int)) for d in days]
    pts = [p for p in pts if p[1] is not None or p[2] is not None]
    if len(pts) < 2:
        return ""
    top = max(max(p[1] or 0, p[2] or 0) for p in pts) or 1
    top = math.ceil(top / 1000) * 1000
    W, H, n = 700, 160, len(pts)

    def X(i):
        return 40 + i * (W - 70) / (n - 1)

    def Y(a):
        return H - 20 - a / top * (H - 40)

    out = f'<svg viewBox="0 0 {W} {H}" class="ex-chart">'
    for a in range(1000, top + 1, 1000):
        out += f'<line x1="40" x2="{W - 20}" y1="{Y(a):.1f}" y2="{Y(a):.1f}" stroke="#2c2c2e"/><text x="0" y="{Y(a) + 4:.1f}" class="ex-ax">{a // 1000}k</text>'
    sleep = [(i, p[1]) for i, p in enumerate(pts) if p[1] is not None]
    if len(sleep) > 1:
        line = " ".join(f"{X(i):.1f},{Y(a):.1f}" for i, a in sleep)
        out += (f'<polygon points="{X(sleep[0][0]):.1f},{H - 20} {line} {X(sleep[-1][0]):.1f},{H - 20}" fill="rgba(61,214,140,.12)"/>'
                f'<polyline points="{line}" fill="none" stroke="#3dd68c" stroke-width="2.5"/>')
    for i, (d, sl, hi) in enumerate(pts):
        if hi and (sl is None or hi > sl):
            c = STAGE.get(d.get("stage"), ("", "#b28cff"))[1] if d.get("stage") == "summit" else "#b28cff"
            out += (f'<line x1="{X(i):.1f}" x2="{X(i):.1f}" y1="{Y(sl or 0):.1f}" y2="{Y(hi):.1f}" stroke="{c}" stroke-width="2" stroke-dasharray="3 3"/>'
                    f'<circle cx="{X(i):.1f}" cy="{Y(hi):.1f}" r="4.5" fill="{c}"/><text x="{X(i) + 8:.1f}" y="{Y(hi) + 4:.1f}" class="ex-lab">{metres(hi)}</text>')
        dd = the_date(d.get("date"))
        out += f'<text x="{X(i):.1f}" y="{H - 4}" text-anchor="middle" class="ex-ax">{dd.day if dd else i + 1}</text>'
    return out + "</svg>"


def day_list(t, days, edit=True):
    camps = {c["id"]: c for c in t.get("camps") or []}
    out = ""
    for d in days:
        dd = the_date(d.get("date"))
        stg = STAGE.get(d.get("stage"))
        camp = camps.get(d.get("camp"))
        el = ""
        if d.get("sleep_alt") or d.get("high_alt"):
            el = f'<b>{metres(d.get("high_alt") or d.get("sleep_alt"))}</b>' + ("sleep " + metres(d.get("sleep_alt")) if d.get("high_alt") and d.get("sleep_alt") else ("high point" if d.get("high_alt") else "sleep"))
        tt = e(d.get("title") or (stg[0] if stg else "Day"))
        out += (f'<div class="ex-day"><div class="ex-dn"{" style=color:" + stg[1] if stg and d.get("stage") == "summit" else ""}>{dd.strftime("%a") if dd else ""}<b>{dd.day if dd else "?"}</b></div>'
                f'<div><div class="ex-tt"{" style=color:" + stg[1] if stg and d.get("stage") in ("summit", "spare") else ""}>{tt}</div>'
                f'<div class="ex-ds">{e(d.get("desc") or "")}{(" · " if d.get("desc") else "") + "Sleep at " + e(camp.get("name")) if camp else ""}</div>'
                + (f'<details class="ex-edit"><summary>Edit</summary>{day_form(t, d)}{btn("Delete day", "day_remove", t, "x", "Delete this day?", row=d["id"])}</details>' if edit else "")
                + f'</div><div class="ex-el">{el}</div></div>')
    return f'<div class="ex-days">{out}</div>' if out else ""


def day_form(t, d=None):
    d = d or {}
    camps = [("", "–")] + [(c["id"], c.get("name") or "Camp") for c in t.get("camps") or []]
    return (f'<form method="post" action="/expeditions/{"day_save" if d else "day_add"}" class="ex-form">{hidden(t, **({"row": d["id"]} if d else {}))}'
            f'<label>Date<input type="date" name="date" value="{e(d.get("date") or "")}" required></label>'
            f'<label>Stage{sel("stage", [("", "–")] + [(k, l) for k, l, _c in STAGES], d.get("stage") or "")}</label>'
            f'<label class="w2">What happens<input name="title" value="{e(d.get("title") or "")}" placeholder="Hike to the hut"></label>'
            f'<label class="w2">Details<input name="desc" value="{e(d.get("desc") or "")}" placeholder="3 h 30, easy path"></label>'
            f'<label>Sleep altitude (m)<input type="number" name="sleep_alt" value="{e(str(d.get("sleep_alt") or ""))}"></label>'
            f'<label>Highest point (m)<input type="number" name="high_alt" value="{e(str(d.get("high_alt") or ""))}"></label>'
            f'<label class="w2">Sleep at{sel("camp", camps, d.get("camp") or "")}</label>'
            f'<button class="w2">{"Save" if d else "Add day"}</button></form>')


def plan_tab(t):
    days = sorted(t.get("days") or [], key=lambda d: d.get("date") or "")
    n = trip_days(t)
    fill = (btn("Make a day for every date", "days_fill", t) if n and len({d.get("date") for d in days}) < n
            else "" if n else '<span class="ex-q">Set the dates (Edit) to fill the days in one go.</span>')
    alt = altitude_svg(days)
    return (f'<section class="ex-two"><div class="card"><p class="ex-lbl">Calendar</p>{calendar(t) or "<p class=sub>Set the dates to see the calendar.</p>"}'
            + (f'<p class="ex-lbl" style="margin-top:18px">Sleeping altitude <span class="ex-r">Climb high, sleep low</span></p>{alt}' if alt else "")
            + f'</div><div class="ex-col"><div class="card"><p class="ex-lbl">Day by day <span class="ex-r">{fill}</span></p>{day_list(t, days) or "<p class=sub>No days yet.</p>"}</div>'
            f'<details class="card ex-addcard"{"" if days else " open"}><summary>+ Add a day</summary>{day_form(t)}</details></div></section>')


def photo_grid(t, album):
    pics = [p for p in t.get("photos") or [] if p.get("album") == album]
    tiles = ""
    for p in pics:
        src = "/media/" + quote(p["file"])
        star = " ★" if t.get("photo") == p["file"] else ""
        tiles += (f'<div class="ex-pic"><a href="{src}" target="_blank"><img src="{src}" loading="lazy" alt=""></a>'
                  f'<div class="ex-picbar">{btn("Banner" + star, "photo_banner", t, "glass", file=p["file"])}'
                  f'{btn("×", "photo_remove", t, "glass", "Remove this photo?", file=p["file"])}</div></div>')
    add = (f'<form method="post" action="/expeditions/photos" enctype="multipart/form-data" class="ex-up">{hidden(t, album=album)}'
           f'<label class="ex-btn ghost sm">+ Add photos<input type="file" name="photos" accept="image/*" multiple onchange="this.form.submit()"></label></form>')
    return f'<div class="ex-pics">{tiles}</div>{add}', len(pics)


def camps_tab(t):
    out = ""
    for c in t.get("camps") or []:
        grid, n = photo_grid(t, "camp:" + c["id"])
        meta = " · ".join(x for x in (c.get("kind") or "", metres(c.get("alt")), (f'{c.get("nights")} night{"" if c.get("nights") == 1 else "s"}' if c.get("nights") else "")) if x)
        out += (f'<section class="card" id="camp-{c["id"]}"><div class="ex-ch"><h3>{e(c.get("name") or "Camp")}</h3><span class="ex-q">{e(meta)}</span></div>'
                + (f'<p class="sub" style="margin:-4px 0 12px">{e(c["notes"])}</p>' if c.get("notes") else "")
                + f'{grid}<details class="ex-edit"><summary>Edit camp</summary>{camp_form(t, c)}'
                f'{btn("Delete camp", "camp_remove", t, "x", "Delete this camp? Its photos stay under Other.", row=c["id"])}</details></section>')
    albums = ""
    for k, label in ALBUMS:
        grid, n = photo_grid(t, k)
        albums += f'<section class="card" id="album-{k}"><p class="ex-lbl"><span>{"▲ " if k == "summit" else ""}{label}</span><span class="ex-r">{n} photos</span></p>{grid}</section>'
    return (f'<p class="ex-lbl" style="margin:6px 0 0">Camps <span class="ex-r">Base camps, high camps, huts</span></p>{out}'
            f'<details class="card ex-addcard"{"" if t.get("camps") else " open"}><summary>+ Add a camp</summary>{camp_form(t)}</details>'
            f'<p class="ex-lbl" style="margin:10px 0 0">Photos</p><div class="ex-albums">{albums}</div>')


def camp_form(t, c=None):
    c = c or {}
    return (f'<form method="post" action="/expeditions/{"camp_save" if c else "camp_add"}" class="ex-form">{hidden(t, **({"row": c["id"]} if c else {}))}'
            f'<label>Name<input name="name" value="{e(c.get("name") or "")}" required placeholder="Base camp, Rifugio Chabod…"></label>'
            f'<label>Type{sel("kind", [(k, k) for k in CAMP_KINDS], c.get("kind") or "Base camp")}</label>'
            f'<label>Altitude (m)<input type="number" name="alt" value="{e(str(c.get("alt") or ""))}"></label>'
            f'<label>Nights<input type="number" name="nights" value="{e(str(c.get("nights") or ""))}"></label>'
            f'<label>Latitude (optional)<input name="lat" value="{e(str(c.get("lat") or ""))}" placeholder="45.5197"></label>'
            f'<label>Longitude (optional)<input name="lon" value="{e(str(c.get("lon") or ""))}" placeholder="7.2669"></label>'
            f'<label class="w2">Notes<input name="notes" value="{e(c.get("notes") or "")}" placeholder="Water, booking, phone…"></label>'
            f'<button class="w2">{"Save" if c else "Add camp"}</button></form>')


def map_tab(t):
    up = (f'<form method="post" action="/expeditions/gpx" enctype="multipart/form-data" class="ex-up">{hidden(t)}'
          f'<label class="ex-btn ghost sm">{"Replace" if t.get("gpx") else "+ Add"} GPX file<input type="file" name="gpx" accept=".gpx,application/gpx+xml,application/xml" onchange="this.form.submit()"></label></form>')
    if not t.get("gpx"):
        return (f'<section class="card"><p class="ex-lbl">Map</p><p class="sub">Add a GPX file of the route (from Komoot, Wikiloc, your watch…). '
                f'MERKUR draws it here on your Mac; nothing is sent anywhere. Camps with a latitude and longitude show on it too.</p>{up}</section>')
    pts, wpts = read_gpx(t["gpx"])
    if not pts and not wpts:
        return f'<section class="card"><p class="ex-lbl">Map</p><p class="sub">Could not read that GPX file.</p>{up}</section>'
    dist, gain, top = track_stats(pts)
    facts = " · ".join(x for x in (f"{dist:.1f} km".replace(".", ",") if dist else "", f"{metres(gain)} up" if gain else "", f"highest {metres(top)}" if top else "") if x)
    prof = profile_svg(pts)
    return (f'<section class="card"><p class="ex-lbl">Map <span class="ex-r">{e(facts)}</span></p><div class="ex-mapbox">{map_svg(t, pts, wpts)}</div>'
            + (f'<p class="ex-lbl" style="margin-top:16px">Elevation</p>{prof}' if prof else "")
            + f'<div class="ex-row" style="margin-top:12px">{up}{btn("Remove GPX", "gpx_remove", t, "x", "Remove the GPX file?")}</div></section>')


def budget_tab(t, rows):
    lines = t.get("budget") or []
    gear = sum(r["cost"] for r in rows)
    total = sum(num(b.get("amount")) or 0 for b in lines) + gear
    n = len(team(t)) or 1
    li = "".join(f'<div class="ex-li"><span>{e(b.get("what"))}</span><span class="ex-row"><b>{euro(num(b.get("amount")) or 0)}</b>'
                 f'{btn("×", "budget_remove", t, "x", row=b["id"])}</span></div>' for b in lines)
    if gear:
        li += f'<div class="ex-li"><span class="ex-amber">Gear still to buy</span><b class="ex-amber">{euro(gear)}</b></div>'
    add = (f'<form method="post" action="/expeditions/budget_add" class="ex-gadd">{hidden(t)}<label>What<input name="what" required placeholder="Flights, hut, fuel…"></label>'
           f'<label>Amount (€)<input name="amount" inputmode="decimal" required></label><button>Add</button></form>')
    return (f'<section class="ex-two"><div class="card"><p class="ex-lbl">Budget <span class="ex-r">Per person <b>{euro(total / n)}</b></span></p>{li or "<p class=sub>Nothing yet.</p>"}'
            f'<div class="ex-li ex-total"><b>Total</b><b>{euro(total)}</b></div><p class="ex-lbl" style="margin-top:18px">Add a cost</p>{add}</div>'
            f'<div class="ex-col">{stat("Total", euro(total), f"for {n} " + ("person" if n == 1 else "people"))}</div></section>')


def check_row(t, c):
    return (f'<form method="post" action="/expeditions/check_toggle" class="ex-ck{" done" if c.get("done") else ""}">{hidden(t, row=c["id"])}'
            f'<button class="ex-tick" title="Tick">{"✓" if c.get("done") else ""}</button><span>{e(c.get("text"))}</span>'
            + (f'<small>{e(the_date(c["due"]).strftime("%-d %b") if the_date(c.get("due")) else c.get("due"))}</small>' if c.get("due") else "") + "</form>")


def emergency_card(t, edit=False):
    rows = t.get("emergency") or []
    if not rows and not edit:
        return ""
    li = "".join(f'<div class="ex-li"><span>{e(r.get("what"))}</span><span class="ex-row"><b>{e(r.get("value"))}</b>'
                 + (btn("×", "emerg_remove", t, "x", row=r["id"]) if edit else "") + "</span></div>" for r in rows)
    add = ""
    if edit:
        add = (f'<form method="post" action="/expeditions/emerg_add" class="ex-gadd">{hidden(t)}<label>What<input name="what" required placeholder="Mountain rescue, hut, hospital"></label>'
               f'<label>Number or place<input name="value" required placeholder="112"></label><button>Add</button></form>')
    return f'<div class="card ex-emerg"><p class="ex-lbl">In an emergency</p>{li}{add}</div>'


def checklist_tab(t):
    checks = t.get("checks") or []
    li = "".join(f'<div class="ex-ckrow">{check_row(t, c)}{btn("×", "check_remove", t, "x", row=c["id"])}</div>' for c in checks)
    add = (f'<form method="post" action="/expeditions/check_add" class="ex-gadd">{hidden(t)}<label>To do<input name="text" required placeholder="Book the hut"></label>'
           f'<label>By (optional)<input type="date" name="due"></label><button>Add</button></form>')
    return (f'<section class="ex-two"><div class="card ex-checks"><p class="ex-lbl">Checklist <span class="ex-r">{sum(bool(c.get("done")) for c in checks)} of {len(checks)}</span></p>{li}'
            f'<p class="ex-lbl" style="margin-top:18px">Add</p>{add}</div><div class="ex-col">{emergency_card(t, edit=True)}</div></section>')


def journal_tab(t):
    st = t.get("status") or "planned"
    grid, n = photo_grid(t, "summit")
    return (f'<section class="ex-two"><div class="card"><p class="ex-lbl">How it went</p>'
            f'<form method="post" action="/expeditions/journal" class="ex-form">{hidden(t)}'
            f'<label>Result{sel("status", STATUSES, st)}</label><label>Summit time<input type="time" name="summit_time" value="{e(t.get("summit_time") or "")}"></label>'
            f'<label>Summit date<input type="date" name="summit_date" value="{e(t.get("summit_date") or "")}"></label>'
            f'<label>Weather<input name="weather" value="{e(t.get("weather") or "")}" placeholder="Clear, wind 30 km/h"></label>'
            f'<label class="w2">Journal<textarea name="journal" rows="10" placeholder="What happened, what to bring next time…">{e(t.get("journal") or "")}</textarea></label>'
            f'<button class="w2">Save</button></form><p class="ex-note">Summit or Turned back moves the expedition to Past.</p></div>'
            f'<div class="card"><p class="ex-lbl">▲ Summit photos <span class="ex-r">{n}</span></p>{grid}</div></section>')


def basics_form(t=None):
    t = t or {}
    f = lambda n, l, typ="text", ph="", req=False: (f'<label>{l}<input type="{typ}" name="{n}" value="{e(str(t.get(n) or ""))}"'
                                                    f'{" placeholder=" + chr(34) + ph + chr(34) if ph else ""}{" required" if req else ""}></label>')
    action = "/expeditions/save" if t.get("id") else "/expeditions/new"
    return (f'<form method="post" action="{action}" enctype="multipart/form-data" class="ex-form">'
            + (f'<input type="hidden" name="id" value="{t["id"]}">' if t.get("id") else "")
            + f("name", "Mountain or name", ph="Gran Paradiso", req=True) + f("altitude", "Summit altitude (m)", "number")
            + f("region", "Where", ph="Valsavarenche, Italy") + f("route", "Route and grade", ph="Normal route, PD")
            + f("start", "First day", "date") + f("end", "Last day", "date")
            + f("start_point", "Start point", ph="Pont") + f("start_alt", "Start altitude (m)", "number")
            + f("gain", "Total gain (m)", "number") + f'<label>Status{sel("status", STATUSES, t.get("status") or "planned")}</label>'
            + f'<label class="w2">Banner photo<input type="file" name="photo" accept="image/*"></label>'
            + (f'<label class="ex-check w2"><input type="checkbox" name="no_photo"> Remove banner photo (use drawn mountains)</label>' if t.get("photo") else "")
            + f'<label class="w2">Notes<textarea name="notes" rows="3">{e(t.get("notes") or "")}</textarea></label>'
            + f'<button class="w2">{"Save" if t.get("id") else "Create expedition"}</button></form>')


def trip_page(conn, tid, q, today=None):
    from .pages import flash
    today = today or date.today()
    t = get_trip(conn, tid)
    if not t:
        return None
    tab = (q.get("tab") or ["overview"])[0]
    rows = gear_rows(t, gear_items(conn))
    msg = (q.get("msg") or [""])[0]
    if tab == "edit":
        body = (f'<section class="card ex-narrow"><p class="ex-lbl">Edit expedition</p>{basics_form(t)}'
                f'<div style="margin-top:14px">{btn("Delete this expedition", "delete", t, "x", "Delete this expedition and everything in it?")}</div></section>')
        return page("expeditions", t.get("name") or "Expedition", EX_CSS + head_banner(t, today) + tabs(t, tab, rows) + flash(msg) + body)
    content = {
        "team": lambda: team_tab(conn, t), "gear": lambda: gear_tab(conn, t, rows, q), "plan": lambda: plan_tab(t),
        "camps": lambda: camps_tab(t), "map": lambda: map_tab(t), "budget": lambda: budget_tab(t, rows),
        "checklist": lambda: checklist_tab(t), "journal": lambda: journal_tab(t),
    }.get(tab, lambda: overview(conn, t, rows, today))()
    return page("expeditions", t.get("name") or "Expedition", EX_CSS + head_banner(t, today) + tabs(t, tab, rows) + flash(msg) + content)


def trip_card(conn, t, today, items, past=False):
    rows = gear_rows(t, items)
    alt = f'<span class="ex-alt">▲ {metres(t.get("altitude"))}</span>' if t.get("altitude") else ""
    n_days = trip_days(t)
    line = dates_text(t) + (f" · {n_days} days" if n_days and n_days > 1 else "")
    if past:
        pics = len(t.get("photos") or [])
        body = f'<div class="ex-row2"><span>{e(line)}</span><span>{f"{pics} photos" if pics else ""}</span></div>'
    else:
        tot = len(rows) or 1
        have = sum(r["state"] == "have" for r in rows)
        buy = sum(r["state"] == "buy" for r in rows)
        miss = len(gaps(t, rows))
        bar = (f'<div class="ex-bar"><u style="width:{100 * have / tot:.0f}%;background:var(--accent)"></u>'
               f'<u style="width:{100 * buy / tot:.0f}%;background:var(--bad)"></u><u style="width:{100 * (tot - have - buy) / tot if rows else 0:.0f}%;background:var(--red)"></u></div>')
        body = (f'<div class="ex-row2"><span>{e(line)}</span>{avatars(t, 26)}</div>{bar}'
                f'<div class="ex-row2"><span>{f"{have} of {len(rows)} gear picks owned" if rows else "No gear picked yet"}</span>'
                + (f'<span class="ex-amber">{miss} missing</span>' if miss else '<span class="ex-green">Nothing missing</span>' if rows else "") + "</div>")
    return (f'<a class="ex-tcard" href="{url(t)}"><div class="ex-ban">{banner_art(t, 460, 150)}<div class="ex-shade"></div>'
            f'{status_pill(t, today)}{alt}</div><div class="ex-body"><div class="ex-t">{e(t.get("name") or "Expedition")}</div>{body}</div></a>')


def list_page(conn, q, today=None):
    from .pages import flash
    today = today or date.today()
    msg = (q.get("msg") or [""])[0]
    trips = all_trips(conn)
    items = gear_items(conn)
    planned = sorted([t for t in trips if not is_past(t, today)], key=lambda t: t.get("start") or "9999")
    past = sorted([t for t in trips if is_past(t, today)], key=lambda t: t.get("start") or "", reverse=True)
    head = (f'<div class="ex-head"><div><p class="ex-eyebrow">Adventure · {len(planned)} planned · {len(past)} done</p><h1 class="ex-h1">Expeditions</h1></div>'
            f'<div class="ex-row"><nav class="ex-seg"><a href="#planned" class="on">Planned</a><a href="#past">Past</a></nav>'
            f'<a class="ex-btn red" href="/expeditions?new=1">+ New expedition</a></div></div>')
    if (q.get("new") or [""])[0]:
        return page("expeditions", "New expedition", EX_CSS + head + flash(msg) + f'<section class="card ex-narrow"><p class="ex-lbl">New expedition</p>{basics_form()}</section>')
    hero = ""
    if planned:
        t = planned[0]
        rows = gear_rows(t, items)
        s = the_date(t.get("start"))
        d = (s - today).days if s else None
        buy = sum(r["cost"] for r in rows)
        meta = "".join(f"<span>{x}</span>" for x in (("▲ " + metres(t.get("altitude"))) if t.get("altitude") else "", e(t.get("region") or ""), e(dates_text(t))) if x)
        if team(t):
            meta += f'<span class="ex-row">{avatars(t, 30)}{e(", ".join(names(t)))}</span>'
        hero = (f'<a class="ex-ban ex-hero" href="{url(t)}">{banner_art(t, 1400, 340)}<div class="ex-shade"></div><div class="ex-in">'
                f'<div><span class="ex-pill glass">Next up{" · " + e(t["route"]) if t.get("route") else ""}</span><div class="ex-hname">{e(t.get("name") or "")}</div><div class="ex-meta">{meta}</div></div>'
                + (f'<div class="ex-hcount"><div class="ex-big">{d} <span>{"day" if d == 1 else "days"}</span></div>'
                   f'<div class="ex-row" style="justify-content:flex-end">{pill(f"Ready {readiness(t, rows)}%", "a")}'
                   + (pill(euro(buy) + " to buy", "glass") if buy else "") + "</div></div>" if d is not None and d >= 0 else "")
                + "</div></a>")
    done = [t for t in past if t.get("status") == "summit"]
    best = max(done, key=lambda t: num(t.get("altitude"), int) or 0) if done else None
    climbed = sum(num(t.get("gain"), int) or 0 for t in done)
    nxt = planned[0] if planned else None
    stats = ""
    if trips:
        best_alt = num(best.get("altitude"), int) if best else None
        nxt_alt = num(nxt.get("altitude"), int) if nxt else None
        stats = ('<section class="ex-stats4">'
                 + stat("Summits", str(len(done)), (f'plus {tb} turned back' if (tb := sum(t.get("status") == "turned_back" for t in past)) else "reached so far"))
                 + stat("Highest", metres(best_alt) if best_alt else "–", e(best.get("name") or "") if best else "No summit yet")
                 + stat("Climbed in total", metres(climbed) if climbed else "–", "on summit days" if climbed else "Add the gain to each trip")
                 + stat("Next goal", metres(nxt_alt) if nxt_alt else "–",
                        (f"<b>+{metres(nxt_alt - best_alt)}</b> above your best" if nxt_alt and best_alt and nxt_alt > best_alt else e(nxt.get("name") or "") if nxt else "Plan one"), "ex-green")
                 + "</section>")
    cards = "".join(trip_card(conn, t, today, items) for t in planned)
    cards += '<a class="ex-tcard ex-add" href="/expeditions?new=1"><span class="ex-plus">+</span>Plan a new expedition</a>'
    past_cards = "".join(trip_card(conn, t, today, items, past=True) for t in past)
    body = (head + flash(msg) + hero + stats + f'<p class="ex-lbl" id="planned" style="margin:10px 0 0">Planned <span class="ex-r">Sorted by date</span></p><section class="ex-grid3">{cards}</section>'
            + (f'<p class="ex-lbl" id="past" style="margin:10px 0 0">Past expeditions <span class="ex-r">Newest first</span></p><section class="ex-past">{past_cards}</section>' if past else
               '<p class="ex-lbl" id="past" style="margin:10px 0 0">Past expeditions</p><p class="sub">When an expedition is over (or marked Summit or Turned back) it moves here.</p>'))
    return page("expeditions", "Expeditions", EX_CSS + body)


# ---------- saving ----------

def back(t, tab="overview", msg="", anchor=""):
    u = f"/expeditions/{t['id']}?tab={tab}"
    return u + ("&msg=" + quote(msg) if msg else "") + (f"#{anchor}" if anchor else "")


def find(lst, row):
    return next((x for x in lst if x.get("id") == row), None)


def basics_from(form, t):
    for k in ("name", "region", "route", "start_point", "notes"):
        t[k] = (form.get(k) or "").strip()
    for k in ("altitude", "start_alt", "gain"):
        t[k] = num(form.get(k), int)
    for k in ("start", "end"):
        t[k] = form.get(k) if the_date(form.get(k)) else ""
    if t["start"] and t["end"] and t["end"] < t["start"]:
        t["start"], t["end"] = t["end"], t["start"]
    t["status"] = form.get("status") if form.get("status") in dict(STATUSES) else "planned"
    return t


def person_from(form, p):
    for k in ("name", "relation", "experience", "role", "blood", "allergies", "emergency"):
        p[k] = (form.get(k) or "").strip()
    for k in ("age", "height", "weight", "fitness"):
        p[k] = num(form.get(k), int)
    p["own_gear"] = bool(form.get("own_gear"))
    return p


def post(conn, path, form, files):
    init(conn)
    action = path[len("/expeditions/"):]
    if action == "new":
        if not (form.get("name") or "").strip():
            return "/expeditions?new=1&msg=" + quote("Give it a name.")
        t = basics_from(form, {})
        f = files.get("photo")
        if f and f[1]:
            t["photo"] = S.save_file(f[1], f[0])
        tid = create_trip(conn, t)
        return f"/expeditions/{tid}?tab=team"
    t = get_trip(conn, num(form.get("id"), int) or 0)
    if not t:
        return "/expeditions"
    row = form.get("row", "")
    if action == "delete":
        conn.execute("DELETE FROM expeditions WHERE id=?", (t["id"],))
        conn.commit()
        return "/expeditions?msg=" + quote("Expedition deleted.")
    if action == "save":
        old_name = {p["id"]: p.get("name") for p in team(t)}
        basics_from(form, t)
        if not t["name"]:
            t["name"] = "Expedition"
        f = files.get("photo")
        if f and f[1]:
            t["photo"] = S.save_file(f[1], f[0])
            t.pop("banner_pos", None)
        elif form.get("no_photo"):
            t.pop("photo", None)
        save_trip(conn, t)
        return back(t, msg="Saved.")
    if action in ("person_add", "person_save"):
        name = (form.get("name") or "").strip()
        if not name:
            return back(t, "team", "A person needs a name.")
        if action == "person_add":
            if name in names(t):
                return back(t, "team", f"{name} is already in the team.")
            p = person_from(form, {"id": rid()})
            t.setdefault("people", []).append(p)
            for g in t.get("gear") or []:  # a new person is counted in picks meant for everyone
                if g.get("mode") == "each" and len(g.get("who") or []) == len(team(t)) - 1:
                    g["who"] = (g.get("who") or []) + [name]
        else:
            p = find(team(t), row)
            if not p:
                return back(t, "team")
            old = p.get("name")
            person_from(form, p)
            if old != name:
                for g in t.get("gear") or []:
                    g["who"] = [name if n == old else n for n in g.get("who") or []]
                    if g.get("carrier") == old:
                        g["carrier"] = name
        save_trip(conn, t)
        return back(t, "team")
    if action == "person_remove":
        p = find(team(t), row)
        if p:
            t["people"] = [x for x in team(t) if x["id"] != row]
            for g in t.get("gear") or []:
                g["who"] = [n for n in g.get("who") or [] if n != p.get("name")]
            save_trip(conn, t)
        return back(t, "team")
    if action == "gear_add":
        cat = (form.get("cat") or "").strip()
        if not cat:
            return back(t, "gear")
        items = [it for it in gear_items(conn).values() if category(it).lower() == cat.lower()]
        mode = "shared" if form.get("mode") == "shared" else "each"
        pick = sorted(items, key=lambda i: i.get("status") != "have")[0]["id"] if len(items) == 1 else None
        t.setdefault("gear", []).append({"id": rid(), "cat": category(items[0]) if items else cat, "item": pick,
                                         "who": [n for n in form.get("who_list") or [] if n in names(t)], "mode": mode})
        save_trip(conn, t)
        return back(t, "gear", anchor="")
    if action == "gear_save":
        g = find(t.get("gear") or [], row)
        if g:
            g["item"] = num(form.get("item"), int)
            g["who"] = [n for n in form.get("who_list") or [] if n in names(t)]
            g["mode"] = "each" if form.get("mode") == "each" else "shared"
            if form.get("carrier"):
                g["carrier"] = form["carrier"]
            save_trip(conn, t)
        return back(t, "gear")
    if action == "gear_remove":
        t["gear"] = [g for g in t.get("gear") or [] if g.get("id") != row]
        save_trip(conn, t)
        return back(t, "gear")
    if action == "gear_fill":
        kind = form.get("kind") if form.get("kind") in dict(GEAR_SOURCES) else "mountaineering"
        have = {g.get("item") for g in t.get("gear") or []}
        ns, added = names(t), 0
        for it in S.list_kind(conn, kind):
            if it["id"] in have:
                continue
            who = [it["who"]] if it.get("who") in ns else ns[:]
            qty = num(it.get("qty"), int) or 1
            t.setdefault("gear", []).append({"id": rid(), "cat": category(it), "item": it["id"], "who": who,
                                             "mode": "each" if qty > 1 and len(who) > 1 else "shared"})
            added += 1
        save_trip(conn, t)
        return back(t, "gear", f"Added {added} items from {dict(GEAR_SOURCES)[kind]}.")
    if action == "gear_want":
        cat, person = (form.get("cat") or "").strip(), (form.get("person") or "").strip()
        if cat:
            S.create(conn, "mountaineering", {"name": cat, "category": cat, "status": "want", "qty": 1,
                                              "who": person if person in names(t) else ""})
        return back(t, "gear", f"{cat} added to Mountaineering as a want for {person}. Pick it here once it has a name and price.")
    if action in ("day_add", "day_save"):
        if not the_date(form.get("date")):
            return back(t, "plan", "Pick a date.")
        d = {"id": rid()} if action == "day_add" else find(t.get("days") or [], row)
        if not d:
            return back(t, "plan")
        d.update(date=form["date"], stage=form.get("stage") if form.get("stage") in STAGE else "", title=(form.get("title") or "").strip(),
                 desc=(form.get("desc") or "").strip(), sleep_alt=num(form.get("sleep_alt"), int), high_alt=num(form.get("high_alt"), int),
                 camp=form.get("camp") if find(t.get("camps") or [], form.get("camp")) else "")
        if action == "day_add":
            t.setdefault("days", []).append(d)
        save_trip(conn, t)
        return back(t, "plan")
    if action == "day_remove":
        t["days"] = [d for d in t.get("days") or [] if d.get("id") != row]
        save_trip(conn, t)
        return back(t, "plan")
    if action == "days_fill":
        s, f = the_date(t.get("start")), the_date(t.get("end"))
        if s and f and (f - s).days < 120:
            have = {d.get("date") for d in t.get("days") or []}
            d = s
            while d <= f:
                if d.isoformat() not in have:
                    t.setdefault("days", []).append({"id": rid(), "date": d.isoformat(), "stage": "travel" if d in (s, f) else "", "title": ""})
                d += timedelta(days=1)
            save_trip(conn, t)
        return back(t, "plan")
    if action in ("camp_add", "camp_save"):
        c = {"id": rid()} if action == "camp_add" else find(t.get("camps") or [], row)
        if not c:
            return back(t, "camps")
        c.update(name=(form.get("name") or "").strip() or "Camp", kind=form.get("kind") if form.get("kind") in CAMP_KINDS else "Base camp",
                 alt=num(form.get("alt"), int), nights=num(form.get("nights"), int), notes=(form.get("notes") or "").strip(),
                 lat=num(form.get("lat")), lon=num(form.get("lon")))
        if action == "camp_add":
            t.setdefault("camps", []).append(c)
        save_trip(conn, t)
        return back(t, "camps", anchor="camp-" + c["id"])
    if action == "camp_remove":
        t["camps"] = [c for c in t.get("camps") or [] if c.get("id") != row]
        for p in t.get("photos") or []:
            if p.get("album") == "camp:" + row:
                p["album"] = "other"
        for d in t.get("days") or []:
            if d.get("camp") == row:
                d["camp"] = ""
        save_trip(conn, t)
        return back(t, "camps")
    if action == "photos":
        album = form.get("album") or "other"
        if not (album in dict(ALBUMS) or (album.startswith("camp:") and find(t.get("camps") or [], album[5:]))):
            album = "other"
        new = [{"file": S.save_file(d, f), "album": album} for f, d in files.get("photos_list") or [] if d]
        t.setdefault("photos", []).extend(new)
        if new and not t.get("photo") and album == "summit":
            t["photo"] = new[0]["file"]
        save_trip(conn, t)
        tab = "journal" if form.get("from") == "journal" else "camps"
        return back(t, tab, f"{len(new)} photo{'s' if len(new) != 1 else ''} added.",
                    anchor=("camp-" + album[5:]) if album.startswith("camp:") else "album-" + album)
    if action in ("photo_remove", "photo_banner"):
        name = form.get("file", "")
        if action == "photo_remove":
            t["photos"] = [p for p in t.get("photos") or [] if p.get("file") != name]
            if t.get("photo") == name:
                t.pop("photo")
        elif any(p.get("file") == name for p in t.get("photos") or []):
            t["photo"] = name
            t.pop("banner_pos", None)
        save_trip(conn, t)
        return back(t, "camps", "Banner changed." if action == "photo_banner" else "")
    if action == "gpx":
        f = files.get("gpx")
        if f and f[1]:
            t["gpx"] = S.save_file(f[1], f[0] if f[0].lower().endswith(".gpx") else "route.gpx")
            save_trip(conn, t)
        return back(t, "map")
    if action == "gpx_remove":
        t.pop("gpx", None)
        save_trip(conn, t)
        return back(t, "map")
    if action == "budget_add":
        amt = num(form.get("amount"))
        if amt is None or not (form.get("what") or "").strip():
            return back(t, "budget", "Add what it is and how much.")
        t.setdefault("budget", []).append({"id": rid(), "what": form["what"].strip(), "amount": amt})
        save_trip(conn, t)
        return back(t, "budget")
    if action == "budget_remove":
        t["budget"] = [b for b in t.get("budget") or [] if b.get("id") != row]
        save_trip(conn, t)
        return back(t, "budget")
    if action == "check_add" and (form.get("text") or "").strip():
        t.setdefault("checks", []).append({"id": rid(), "text": form["text"].strip(), "done": False,
                                           "due": form.get("due") if the_date(form.get("due")) else ""})
        save_trip(conn, t)
        return back(t, "checklist")
    if action == "check_toggle":
        c = find(t.get("checks") or [], row)
        if c:
            c["done"] = not c.get("done")
            save_trip(conn, t)
        return form.get("back") or back(t, "checklist")
    if action == "check_remove":
        t["checks"] = [c for c in t.get("checks") or [] if c.get("id") != row]
        save_trip(conn, t)
        return back(t, "checklist")
    if action == "emerg_add" and (form.get("what") or "").strip():
        t.setdefault("emergency", []).append({"id": rid(), "what": form["what"].strip(), "value": (form.get("value") or "").strip()})
        save_trip(conn, t)
        return back(t, "checklist")
    if action == "emerg_remove":
        t["emergency"] = [r for r in t.get("emergency") or [] if r.get("id") != row]
        save_trip(conn, t)
        return back(t, "checklist")
    if action == "journal":
        t["status"] = form.get("status") if form.get("status") in dict(STATUSES) else "planned"
        for k in ("summit_time", "summit_date", "weather", "journal"):
            t[k] = (form.get(k) or "").strip()
        save_trip(conn, t)
        return back(t, "journal", "Saved.")
    return back(t)


def get(conn, path, q):
    init(conn)
    if path == "/expeditions":
        return list_page(conn, q)
    m = re.fullmatch(r"/expeditions/(\d+)", path)
    if m:
        return trip_page(conn, int(m.group(1)), q)
    return None


EX_CSS = """<style>
:root{--ex-card2:#242426}
.ex-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
.ex-eyebrow{color:var(--red);font-size:13px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;margin:0 0 4px}
h1.ex-h1{font-size:34px;letter-spacing:-.025em}
.ex-lbl{font-size:13px;color:var(--quiet);letter-spacing:.04em;text-transform:uppercase;margin:0 0 12px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.ex-r{text-transform:none;letter-spacing:0;font-size:13px;color:var(--quiet)}.ex-r b{color:var(--ink)}
a.ex-r{text-decoration:none;color:var(--red)}
.ex-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.ex-q{color:var(--quiet);font-size:13px}
.ex-note{font-size:12px;color:#6e6e73;margin:12px 0 0}
.ex-big{font-size:40px;font-weight:700;letter-spacing:-.035em;line-height:1.05}
.ex-big span{font-size:20px;font-weight:600;color:var(--quiet)}
.ex-green{color:var(--accent)}.ex-amber{color:var(--bad)}
.ex-seg{display:flex;background:var(--card);border-radius:10px;padding:3px}
.ex-seg a{padding:6px 16px;border-radius:8px;font-size:14px;color:var(--quiet);text-decoration:none}
.ex-seg a.on{background:#3a3a3c;color:var(--ink);font-weight:600}
.ex-btn,button.ex-btn{width:auto;line-height:1.25;border:0;border-radius:11px;padding:10px 16px;font-weight:600;font-size:14.5px;text-decoration:none;display:inline-flex;align-items:center;gap:6px;white-space:nowrap;cursor:pointer;color:var(--ink);background:#2c2c2e}
.ex-btn.red{background:var(--red);color:#fff}
.ex-btn.sm{padding:6px 11px;font-size:13px;border-radius:9px}
.ex-btn.glass{background:rgba(0,0,0,.55);color:#fff;padding:4px 9px;font-size:12px;border-radius:8px}
.ex-btn,button.ex-tick,button.ex-xbtn{min-height:0}
.ex-notes{white-space:pre-wrap;margin:0;color:var(--ink);font-size:15px}
.ex-ch{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.ex-ch h3{margin:0;font-size:19px;letter-spacing:-.02em}
.ex-full{width:100%;justify-content:center;margin-top:10px}
form.ex-inline{display:inline;margin:0}
.ex-pill{display:inline-flex;align-items:center;gap:6px;border-radius:20px;padding:4px 11px;font-size:12.5px;font-weight:600;white-space:nowrap;text-decoration:none}
.ex-pill.g{background:rgba(61,214,140,.16);color:var(--accent)}
.ex-pill.a{background:rgba(255,178,36,.14);color:var(--bad)}
.ex-pill.r{background:var(--red-soft);color:#ff6b70}
.ex-pill.n{background:#2c2c2e;color:var(--quiet)}
.ex-pill.glass{background:rgba(0,0,0,.45);color:#fff;backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
.ex-av{border-radius:50%;display:inline-grid;place-items:center;font-weight:700;color:#000;flex:none}
.ex-avs{display:inline-flex}.ex-avs .ex-av{box-shadow:0 0 0 2px var(--card);margin-left:-6px}.ex-avs .ex-av:first-child{margin-left:0}
.ex-bar{height:6px;border-radius:4px;background:#2c2c2e;overflow:hidden;display:flex}
.ex-bar u{display:block;height:100%;background:var(--accent)}
.ex-ban{position:relative;border-radius:var(--r);overflow:hidden;background:#0b1220;display:block;color:#fff;text-decoration:none}
.ex-mt{position:absolute;inset:0;width:100%;height:100%;display:block;object-fit:cover}
.ex-shade{position:absolute;inset:0;background:linear-gradient(180deg,rgba(0,0,0,0) 35%,rgba(0,0,0,.78))}
.ex-hero{min-height:340px;display:flex;align-items:flex-end}
.ex-in{position:relative;padding:26px;display:flex;justify-content:space-between;align-items:flex-end;gap:20px;width:100%;flex-wrap:wrap}
.ex-hname{font-size:56px;font-weight:800;letter-spacing:-.04em;line-height:1;margin:8px 0 10px}
.ex-meta{display:flex;gap:18px;color:#d1d1d6;font-size:15px;flex-wrap:wrap;align-items:center}
.ex-hcount{text-align:right}.ex-hcount .ex-big{font-size:64px}.ex-hcount .ex-big span{color:#d1d1d6}
.ex-stats4{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.ex-grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.ex-past{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.ex-tcard{background:var(--card);border-radius:var(--r);overflow:hidden;display:flex;flex-direction:column;text-decoration:none;color:var(--ink)}
.ex-tcard:hover{box-shadow:inset 0 0 0 1px #48484a}
.ex-tcard .ex-ban{border-radius:0;height:150px}
.ex-past .ex-tcard .ex-ban{height:120px}
.ex-tcard .ex-ban .ex-pill{position:absolute;left:12px;top:12px}
.ex-alt{position:absolute;right:14px;bottom:10px;font-weight:700;font-size:15px;color:#fff}
.ex-body{padding:14px 16px 16px;display:flex;flex-direction:column;gap:8px}
.ex-t{font-size:19px;font-weight:700;letter-spacing:-.02em}
.ex-row2{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13.5px;color:var(--quiet)}
.ex-add{border:1.5px dashed #3a3a3c;background:transparent;align-items:center;justify-content:center;min-height:250px;color:var(--quiet);gap:8px;font-weight:600}
.ex-plus{width:46px;height:46px;border-radius:50%;background:var(--card);display:grid;place-items:center;font-size:26px;color:var(--red)}
.ex-tban{min-height:380px;display:flex;flex-direction:column;justify-content:space-between}
.ex-top{position:relative;display:flex;justify-content:space-between;padding:18px 20px}
.ex-bot{position:relative;padding:0 26px 24px;display:flex;justify-content:space-between;align-items:flex-end;gap:20px;flex-wrap:wrap}
h1.ex-name{font-size:64px;font-weight:800;letter-spacing:-.045em;line-height:.95;margin:8px 0 12px}
h1.ex-name::after{display:none}
.ex-facts{display:flex;gap:26px;flex-wrap:wrap}
.ex-facts div{font-size:12px;color:#c7c7cc;letter-spacing:.05em;text-transform:uppercase}
.ex-facts b{display:block;font-size:19px;color:#fff;letter-spacing:-.01em;text-transform:none;margin-top:2px}
.ex-count{text-align:right}.ex-count b{display:block;font-size:58px;letter-spacing:-.04em;line-height:1}.ex-count span{color:#d1d1d6}
.ex-tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);overflow-x:auto;scrollbar-width:none}
.ex-tabs::-webkit-scrollbar{display:none}
.ex-tabs a{padding:10px 14px;color:var(--quiet);font-size:15px;white-space:nowrap;text-decoration:none}
.ex-tabs a.on{color:var(--ink);font-weight:600;box-shadow:inset 0 -2px 0 var(--red)}
.ex-tabs em{font-style:normal;font-size:11.5px;background:#2c2c2e;border-radius:10px;padding:1px 7px;margin-left:6px;color:var(--quiet)}
.ex-ready{display:grid;grid-template-columns:1.2fr 1fr 1fr 1fr;gap:14px}
.ex-ringrow{display:flex;gap:16px;align-items:center}.ex-ring{flex:none}
.ex-say{font-weight:600;font-size:17px}
.ex-two{display:grid;grid-template-columns:minmax(0,1.75fr) minmax(330px,1fr);gap:14px;align-items:start}
.ex-col{display:flex;flex-direction:column;gap:14px;min-width:0}
.ex-narrow{max-width:760px}
.ex-li{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-top:1px solid var(--line);font-size:14.5px;gap:10px}
.ex-li:first-of-type{border-top:0}
.ex-total{font-size:16px;border-top:1px solid #3a3a3c}
.ex-team{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.ex-person{background:var(--ex-card2);border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:10px;min-width:0}
.ex-ph{display:flex;gap:12px;align-items:center}.ex-ph .ex-pill{margin-left:auto}
.ex-pn{font-weight:700;font-size:17px}
.ex-person dl{display:grid;grid-template-columns:auto 1fr;gap:5px 12px;margin:0;font-size:13.5px}
.ex-person dt{color:var(--quiet)}.ex-person dd{margin:0;text-align:right}
.ex-dots{display:inline-flex;gap:3px;vertical-align:middle}.ex-dots i{width:8px;height:8px;border-radius:50%;background:#3a3a3c}.ex-dots i.f{background:var(--accent)}
.ex-addp{border:1.5px dashed #3a3a3c;background:transparent}
.ex-addp summary,.ex-addcard summary,.ex-edit summary{cursor:pointer;color:var(--quiet);font-weight:600;font-size:14px;list-style:none}
.ex-addp summary::-webkit-details-marker,.ex-addcard summary::-webkit-details-marker,.ex-edit summary::-webkit-details-marker{display:none}
.ex-addcard summary{color:var(--ink)}
.ex-edit summary{font-size:12.5px;font-weight:500;margin-top:4px}
.ex-edit[open] summary{margin-bottom:10px}
.ex-form{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px}
.ex-form>label,.ex-gadd>label,.ex-f{display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--quiet);min-width:0}
.ex-form .w2{grid-column:1/-1}
.ex-form input,.ex-form select,.ex-form textarea,.ex-gadd input,.ex-gadd select{width:100%}
.ex-form label.ex-check{flex-direction:row;align-items:center;gap:8px;font-size:14px;color:var(--ink)}
.ex-form label.ex-check input{width:auto}
.ex-gcat{font-size:12px;color:var(--quiet);letter-spacing:.06em;text-transform:uppercase;padding:16px 0 6px;display:flex;justify-content:space-between}
.ex-gcat:first-of-type{padding-top:0}
.ex-grow{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(170px,1fr) 64px 130px;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--line);font-size:14px;margin:0}
.ex-cat{color:var(--quiet);font-size:13px;overflow:hidden;text-overflow:ellipsis}
select.ex-pick{width:100%;min-width:0;text-overflow:ellipsis}
.ex-grow.miss select.ex-pick{box-shadow:inset 0 0 0 1px rgba(229,72,77,.6);color:#ff8a8e}
.ex-who{display:flex;gap:5px;align-items:center;flex-wrap:wrap}
select.ex-small{min-height:32px;width:auto;font-size:12.5px;padding:4px 26px 4px 8px;background-position:right 8px center}
.ex-whobox{position:relative;cursor:pointer;line-height:0}
.ex-whobox input{position:absolute;opacity:0;pointer-events:none}
.ex-whobox .ex-av{opacity:.22;transition:opacity .15s}
.ex-whobox input:checked+.ex-av{opacity:1}
.ex-w{color:var(--quiet);text-align:right;font-variant-numeric:tabular-nums;font-size:13px}
.ex-st{display:flex;justify-content:flex-end;align-items:center;gap:4px}
button.ex-xbtn{width:auto;background:none;border:0;color:#6e6e73;font-size:18px;padding:0 4px;cursor:pointer;line-height:1}
button.ex-xbtn:hover{color:var(--red);background:none}
.ex-gadd{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap}
.ex-gadd>label{flex:1;min-width:150px}
.ex-gadd button{width:auto}
.ex-packs{display:flex;flex-direction:column;gap:14px}
.ex-pkt{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:14px}
.ex-pkt>span{display:flex;gap:8px;align-items:center}
.ex-pk .ex-bar{height:10px}
.ex-calm{font-size:13px;font-weight:600;margin:4px 0 8px}
.ex-cal{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:5px;margin-bottom:14px}
.ex-dh{font-size:11.5px;color:var(--quiet);letter-spacing:.04em;text-transform:uppercase;padding-left:4px}
.ex-d{background:var(--ex-card2);border-radius:9px;min-height:62px;padding:6px 7px;font-size:12px;color:var(--quiet);display:flex;flex-direction:column;justify-content:space-between;overflow:hidden}
.ex-d.o{background:transparent}
.ex-d b{font-size:11.5px;color:var(--ink);font-weight:600;line-height:1.15;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.ex-d.trip{box-shadow:inset 0 0 0 1px #48484a;color:var(--ink)}
.ex-d.st-travel{background:rgba(100,168,255,.14)}.ex-d.st-travel b{color:#64a8ff}
.ex-d.st-approach{background:rgba(61,214,140,.13)}.ex-d.st-approach b{color:var(--accent)}
.ex-d.st-acclimatise{background:rgba(178,140,255,.14)}.ex-d.st-acclimatise b{color:#b28cff}
.ex-d.st-summit{background:var(--red-soft);box-shadow:inset 0 0 0 1.5px var(--red)}.ex-d.st-summit b{color:#ff8a8e}
.ex-d.st-spare{background:repeating-linear-gradient(135deg,#242426 0 6px,#1c1c1e 6px 12px)}.ex-d.st-spare b{color:var(--bad)}
.ex-d.st-descent{background:rgba(47,183,164,.13)}.ex-d.st-descent b{color:#2fb7a4}
.ex-d.st-rest{background:#2c2c2e}
.ex-legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--quiet);margin:-4px 0 6px}
.ex-legend span{display:inline-flex;align-items:center;gap:6px}
.ex-legend i{width:10px;height:10px;border-radius:3px;display:inline-block}
.ex-chart{display:block;width:100%;height:auto}
.ex-chart .ex-ax{fill:#6e6e73;font-size:11px}
.ex-chart .ex-lab{fill:#f2f2f7;font-size:12px;font-weight:600}
.ex-days{display:flex;flex-direction:column;margin-top:4px}
.ex-day{display:grid;grid-template-columns:48px 1fr auto;gap:12px;padding:11px 0;border-top:1px solid var(--line);align-items:start}
.ex-day:first-child{border-top:0}
.ex-dn{font-size:12px;color:var(--quiet);line-height:1.2}.ex-dn b{display:block;font-size:20px;color:var(--ink);letter-spacing:-.02em}
.ex-tt{font-weight:600;font-size:15px}.ex-ds{color:var(--quiet);font-size:13px;margin-top:2px}
.ex-el{text-align:right;font-size:12.5px;color:var(--quiet);white-space:nowrap}.ex-el b{display:block;color:var(--ink);font-size:14px}
.ex-pics{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.ex-pics:empty{display:none}
.ex-pic{position:relative;border-radius:10px;overflow:hidden;aspect-ratio:4/3;background:#2c2c2e}
.ex-pic img{width:100%;height:100%;object-fit:cover;display:block}
.ex-picbar{position:absolute;right:6px;top:6px;display:flex;gap:4px;opacity:.9}
.ex-up{margin-top:10px}
.ex-up input[type=file]{display:none}
.ex-albums{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.ex-albums #album-summit{grid-column:1/-1}
.ex-mapbox{border-radius:12px;overflow:hidden}
.ex-map{display:block;width:100%;height:auto}
.ex-map .ex-mt1{fill:#f2f2f7;font-size:13px;font-weight:600}.ex-map .ex-mt1.s{font-size:11.5px;font-weight:500}
.ex-map .ex-mt2{fill:#98989d;font-size:11.5px}
.ex-checks form.ex-ck{display:flex;gap:10px;align-items:center;padding:8px 0;font-size:14.5px;border-top:1px solid var(--line);margin:0;flex:1}
.ex-checks .ex-ckrow:first-of-type form.ex-ck,.ex-checks>form.ex-ck:first-of-type{border-top:0}
.ex-ckrow{display:flex;align-items:center;gap:8px}
.ex-checks button.ex-tick{width:22px;height:22px;min-width:22px;max-width:22px;flex:none;line-height:1;border-radius:50%;border:1.5px solid #48484a;background:none;padding:0;display:grid;place-items:center;font-size:12px;color:#000;cursor:pointer}
.ex-ck.done button.ex-tick{background:var(--accent);border-color:var(--accent)}
.ex-ck.done span{color:var(--quiet);text-decoration:line-through}
.ex-ck small{margin-left:auto;color:var(--quiet);font-size:12.5px}
.ex-emerg{background:linear-gradient(180deg,rgba(229,72,77,.12),rgba(229,72,77,.04));box-shadow:inset 0 0 0 1px rgba(229,72,77,.3)}
.ex-emerg .ex-lbl{color:#ff8a8e}
.ex-chip{background:#2c2c2e;border-radius:20px;padding:4px 11px;font-size:12.5px;color:var(--quiet);white-space:nowrap;text-decoration:none}
.ex-chip.on{background:var(--red-soft);color:var(--ink);box-shadow:inset 0 0 0 1px var(--red)}
@media (max-width:1100px){.ex-two{grid-template-columns:1fr}.ex-ready{grid-template-columns:1fr 1fr}.ex-team{grid-template-columns:1fr 1fr}.ex-past{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:720px){
  .ex-head{flex-direction:column;align-items:flex-start}
  h1.ex-h1{font-size:30px}
  .ex-hero{min-height:300px}.ex-in{padding:18px}.ex-hname{font-size:40px}.ex-hcount{text-align:left}.ex-hcount .ex-big{font-size:44px}
  .ex-stats4{grid-template-columns:1fr 1fr;gap:10px}.ex-stats4 .ex-big,.ex-ready .ex-big{font-size:30px}
  .ex-grid3{grid-template-columns:1fr}
  .ex-past{grid-template-columns:1fr 1fr;gap:10px}.ex-past .ex-tcard .ex-ban{height:90px}.ex-past .ex-t{font-size:15px}.ex-past .ex-row2{font-size:12px}
  .ex-add{min-height:90px;flex-direction:row}
  .ex-tban{min-height:320px}h1.ex-name{font-size:42px}.ex-bot{padding:0 16px 16px}
  .ex-facts{gap:16px}.ex-facts b{font-size:16px}.ex-count b{font-size:40px}
  .ex-ready{gap:10px}.ex-ready .ex-wide{grid-column:1/-1}
  .ex-team,.ex-albums{grid-template-columns:1fr}
  .ex-form{grid-template-columns:1fr}
  .ex-grow{grid-template-columns:minmax(0,1fr) auto;gap:6px 10px;padding:11px 0}
  .ex-grow select.ex-pick{grid-column:1/-1}
  .ex-w{display:none}
  .ex-d{min-height:46px;padding:4px;border-radius:7px;font-size:11px}.ex-d b{display:none}
  .ex-dh{font-size:10px;padding:0;text-align:center}
  .ex-pics{grid-template-columns:repeat(2,1fr)}
}
</style>"""
