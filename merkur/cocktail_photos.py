"""Cocktails > Photos: the Mac looks up 3 photos for each cocktail without one, and you tap the one you like.

Photos come from TheCocktailDB and Wikimedia Commons. Only the cocktail's name is sent; the chosen
photo is kept in data/media like any other upload, the others are deleted."""
import json
import subprocess
import threading
import urllib.request
from urllib.parse import quote, urlencode

from . import store as S
from .db import connect
from .server import e, page

PICKS = S.MEDIA / "picks"
UA = "MERKUR/1.0 (private home dashboard; cocktail photos)"
SCHEMA = """
CREATE TABLE IF NOT EXISTS cocktail_photo (
    item_id  INTEGER PRIMARY KEY,
    state    TEXT NOT NULL DEFAULT 'ready'   -- ready: candidates waiting, none: nothing found or none liked, done: picked
);
"""
_job = {"running": False, "done": 0, "total": 0}
_lock = threading.Lock()


def init(conn):
    conn.executescript(SCHEMA)


def get(url, limit=6_000_000):
    """Bytes at a URL; falls back to the Mac's curl when Python has no certificates installed."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(limit)
    except Exception:
        out = subprocess.run(["curl", "-sSL", "-m", "25", "-A", UA, url], capture_output=True, timeout=30)
        if out.returncode != 0:
            raise OSError(out.stderr.decode()[:200])
        return out.stdout[:limit]


def candidates(title):
    """Up to 3 image URLs for a cocktail name."""
    urls = []
    try:
        data = json.loads(get("https://www.thecocktaildb.com/api/json/v1/1/search.php?" + urlencode({"s": title})))
        drinks = data.get("drinks") or []
        exact = [d for d in drinks if (d.get("strDrink") or "").lower() == title.lower()]
        for d in (exact or drinks)[:1]:
            if d.get("strDrinkThumb"):
                urls.append(d["strDrinkThumb"])
    except Exception:
        pass
    for q in (f'"{title}" cocktail', f"{title} cocktail", f"{title} drink"):
        if len(urls) >= 3:
            break
        try:
            data = json.loads(get("https://commons.wikimedia.org/w/api.php?" + urlencode({
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 10,
                "gsrsearch": q + " filetype:bitmap", "prop": "imageinfo", "iiprop": "url|mime", "iiurlwidth": 800})))
            pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
            for p in pages:
                info = (p.get("imageinfo") or [{}])[0]
                u = info.get("thumburl") or info.get("url")
                if u and info.get("mime") in ("image/jpeg", "image/png", "image/webp") and u not in urls:
                    urls.append(u)
                if len(urls) >= 3:
                    break
        except Exception:
            pass
    return urls[:3]


def files(item_id):
    return sorted(PICKS.glob(f"{item_id}-*.*")) if PICKS.exists() else []


def fetch_all():
    conn = connect()
    try:
        init(conn)
        seen = {r[0] for r in conn.execute("SELECT item_id FROM cocktail_photo")}
        todo = [it for it in S.list_kind(conn, "cocktails") if not it.get("photo") and it["id"] not in seen]
        _job.update(total=len(todo), done=0)
        PICKS.mkdir(parents=True, exist_ok=True)
        for it in todo:
            n = 0
            for i, u in enumerate(candidates(it.get("title") or "")):
                try:
                    data = get(u)
                    if len(data) > 2000:
                        ext = "png" if data[:4] == b"\x89PNG" else "webp" if data[8:12] == b"WEBP" else "jpg"
                        (PICKS / f"{it['id']}-{i + 1}.{ext}").write_bytes(data)
                        n += 1
                except Exception:
                    pass
            conn.execute("INSERT OR REPLACE INTO cocktail_photo(item_id, state) VALUES (?,?)", (it["id"], "ready" if n else "none"))
            conn.commit()
            _job["done"] += 1
    finally:
        conn.close()
        _job["running"] = False


def start():
    with _lock:
        if _job["running"]:
            return
        _job["running"] = True
    threading.Thread(target=fetch_all, daemon=True).start()


def photos_page(conn, q, msg=""):
    from .bar import BAR_CSS, tabs_html
    from .pages import flash, header
    init(conn)
    states = {r[0]: r[1] for r in conn.execute("SELECT item_id, state FROM cocktail_photo")}
    items = sorted(S.list_kind(conn, "cocktails"), key=lambda it: str(it.get("title", "")).lower())
    waiting = [it for it in items if not it.get("photo") and it["id"] not in states]
    if waiting:
        start()
    rows = ""
    for it in items:
        fs = files(it["id"])
        if it.get("photo") or states.get(it["id"]) != "ready" or not fs:
            continue
        pics = "".join(
            f'<button class="pick" name="file" value="{e(f.name)}" title="Use this photo">'
            f'<img src="/media/picks/{quote(f.name)}" alt="" loading="lazy"></button>' for f in fs)
        rows += (f'<section class="card"><form method="post" action="/cocktails/photo">'
                 f'<input type="hidden" name="id" value="{it["id"]}"><div class="row-head"><h2>{e(it.get("title") or "")}</h2>'
                 '<button class="x" name="file" value="">None of these</button></div>'
                 f'<div class="picks">{pics}</div></form></section>')
    none = sum(1 for it in items if not it.get("photo") and states.get(it["id"]) == "none")
    have = sum(1 for it in items if it.get("photo"))
    status = f"{have} of {len(items)} cocktails have a photo."
    refresh = ""
    if _job["running"]:
        status = f'Finding photos… {_job["done"]} of {_job["total"]} cocktails checked. This page refreshes by itself. ' + status
        refresh = '<meta http-equiv="refresh" content="6">'
    elif none:
        status += f" {none} without a good match: add those by hand with Edit."
    body = rows or ('<section class="card"><p class="sub">Nothing to choose right now.</p></section>' if not _job["running"] else "")
    css = """<style>
.picks{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
button.pick{padding:0;background:var(--bg);border:2px solid transparent;border-radius:12px;overflow:hidden;aspect-ratio:1}
button.pick:hover{border-color:var(--red);filter:none}
button.pick img{width:100%;height:100%;object-fit:cover;display:block}
.photo-list{display:flex;flex-direction:column;gap:14px;max-width:900px}
</style>"""
    return page("cocktails", "Cocktail photos", refresh + BAR_CSS + css + header("Cocktails") + tabs_html("photos") + flash(msg)
                + f'<div class="photo-list"><p class="sub">Tap the photo you like most. {status}</p>{body}</div>')


def pick(conn, form):
    init(conn)
    if not str(form.get("id", "")).isdigit():
        return "/cocktails?show=photos"
    item_id = int(form["id"])
    it = S.get(conn, item_id)
    chosen = next((f for f in files(item_id) if f.name == form.get("file")), None)
    if it and chosen:
        name = S.save_file(chosen.read_bytes(), chosen.name)
        data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
        data["photo"] = name
        S.update(conn, item_id, data)
    for f in files(item_id):
        f.unlink()
    conn.execute("INSERT OR REPLACE INTO cocktail_photo(item_id, state) VALUES (?,?)", (item_id, "done" if chosen else "none"))
    conn.commit()
    return "/cocktails?show=photos"
