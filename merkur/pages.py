"""Every page except Budget: the collections, Inbox, Sheets, Home and Search."""
import json
import re
import threading
from datetime import date, datetime
from urllib.parse import quote, urlparse

from . import ai
from . import budget as B
from . import finance as F
from . import store as S
from .db import connect
from .server import e, eur, page

RECIPE_LIKE = ("recipes", "desserts", "cocktails")
DETAIL_KINDS = ("notes", "projects") + RECIPE_LIKE + S.BELONGING_KINDS
PROJECT_ORDER = ["in progress", "planning", "idea", "paused", "done"]
KIT_NAMES = list(S.DEFAULT_KITS)  # refreshed from the database on every gear page
TAG_NAMES = []  # tags already used in this part of the app, refreshed on every recipe or belongings page; offered while typing a tag
CATEGORY_NAMES = []  # categories already used in the open belongings tab
PEOPLE = []  # names of everyone with a login, offered as "Whose wish"
WISH_CATEGORY = {"inventory": "tech", "books": "books"}  # wishlist category for a wish copied from these; gear is hobby

INBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    text        TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    file        TEXT NOT NULL DEFAULT '',   -- name in data/media
    file_name   TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'new', -- new, sorting, review, filed
    guess       TEXT NOT NULL DEFAULT '',    -- JSON from the AI
    note        TEXT NOT NULL DEFAULT '',    -- why it is waiting for you
    target      TEXT NOT NULL DEFAULT ''     -- 'notes:12', 'spending:4', 'sheet:2'
);
CREATE TABLE IF NOT EXISTS ai_examples (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    summary     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init(conn):
    S.init(conn)
    F.init(conn)
    conn.executescript(INBOX_SCHEMA)
    # an item left half-sorted when the app stopped is retried
    conn.execute("UPDATE inbox SET status='new' WHERE status='sorting'")
    conn.commit()


def people(conn):
    """(user id, name) for everyone with a login: the first name from their profile, else the username."""
    from . import auth
    out = []
    for u in auth.users(conn):
        try:
            full = (auth.get_profile(conn, u["id"]).get("full_name") or "").strip()
        except Exception:
            full = ""
        out.append((u["id"], full.split()[0] if full else u["username"]))
    return out


def me(conn):
    """Name of the person logged in on this request, or '' outside a request."""
    from . import auth
    uid = getattr(auth.CURRENT, "user_id", None)
    return next((n for i, n in people(conn) if i == uid), "")


def data_of(it):
    return {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}


def cols(left, right):
    return f'<div class="cols"><div class="col-in">{left}</div><div class="col-list">{right}</div></div>'


def header(title, extra=""):
    return f'<header class="top"><h1>{e(title)}</h1>{extra}</header>'


def flash(msg):
    return f'<p class="flash">{e(msg)}</p>' if msg else ""


def del_form(action, item_id, what, extra=""):
    return (f'<form method="post" action="{action}"><input type="hidden" name="id" value="{item_id}">{extra}'
            f'<button class="x" onclick="return confirm(\'Delete this {e(what)}?\')">Delete</button></form>')


def media_url(name):
    return "/media/" + quote(name)


def fmt_date(d):
    try:
        return datetime.strptime(d, "%Y-%m-%d").strftime("%d %b %Y")
    except (TypeError, ValueError):
        return d or ""


def lines(text):
    return [l.strip() for l in str(text or "").splitlines() if l.strip()]


def paragraphs(text):
    return "".join(f"<p>{e(p)}</p>" for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()).replace("\n", "<br>")


# ---------- collection pages ----------

def step_row(text="", info=""):
    return (f'<li class="step-row"><textarea name="step" rows="2" placeholder="What to do">{e(text)}</textarea>'
            f'<textarea name="step_info" rows="1" class="step-info" placeholder="Info (optional): a tip, timing, why">{e(info)}</textarea>'
            '<button type="button" class="x" data-remove-step aria-label="Remove step">×</button></li>')


def buy_row(r=None):
    r = r or {}
    price = f"{r['price']:.2f}".replace(".", ",") if isinstance(r.get("price"), (int, float)) else ""
    return (f'<li class="buy-row"><input name="buy_url" type="url" inputmode="url" placeholder="Link (https://...)" value="{e(r.get("url", ""))}">'
            f'<input name="buy_store" placeholder="Store" value="{e(r.get("store", ""))}">'
            f'<input name="buy_price" inputmode="decimal" placeholder="Price €" value="{e(price)}">'
            '<button type="button" class="x" data-remove-row aria-label="Remove link">×</button></li>')


def tag_chip(t):
    return (f'<span class="chip">{e(t)}<input type="hidden" name="tag" value="{e(t)}">'
            f'<button type="button" class="chip-x" aria-label="Remove {e(t)}">×</button></span>')


def field_input(name, label, typ, opts, value, values=None):
    v = "" if value is None else value
    if typ == "steps":
        infos = (values or {}).get("step_info") or []
        rows = "".join(step_row(t, infos[i] if i < len(infos) else "") for i, t in enumerate(lines(v))) or step_row()
        return (f'<div class="wide steps-edit"><span class="lbl">{e(label)}</span><ol class="step-rows">{rows}</ol>'
                '<button type="button" class="add-row" data-add-step>+ Add step</button></div>')
    if typ == "buy":
        rows = "".join(buy_row(r) for r in (v or [])) or buy_row()
        return (f'<div class="wide steps-edit"><span class="lbl">{e(label)}</span><ul class="buy-rows">{rows}</ul>'
                '<button type="button" class="add-row" data-add-row>+ Add link</button></div>')
    if typ == "category":
        return (f'<label>{e(label)}<input name="{name}" list="catnames" value="{e(str(v))}" autocomplete="off"></label>'
                '<datalist id="catnames">' + "".join(f'<option value="{e(c)}">' for c in CATEGORY_NAMES) + '</datalist>')
    if typ == "tags":
        chips = "".join(tag_chip(t) for t in S.split_tags(v))
        return (f'<div class="wide tag-edit"><span class="lbl">{e(label)}</span><div class="chips">{chips}</div>'
                '<div class="tag-add"><input type="text" list="tagnames" placeholder="Type a tag" enterkeyhint="done" autocomplete="off">'
                '<button type="button" class="add-row">Add</button></div>'
                '<datalist id="tagnames">' + "".join(f'<option value="{e(t)}">' for t in TAG_NAMES) + '</datalist></div>')
    if typ == "area":
        return (f'<label class="wide">{e(label)}<textarea id="f-{name}" name="{name}" '
                f'rows="{6 if name in ("body", "ingredients", "steps", "notes") else 3}">{e(str(v))}</textarea></label>')
    if typ == "select":
        options = "".join(f'<option{" selected" if o == v else ""}>{e(o)}</option>' for o in opts)
        return f'<label>{e(label)}<select name="{name}">{options}</select></label>'
    if typ == "check":
        return f'<label class="check wide"><input type="checkbox" name="{name}" value="1"{" checked" if v else ""}> {e(label)}</label>'
    if typ == "photo":
        current = f'<img class="thumb" src="{media_url(v)}" alt="">' if v else ""
        return f'<label class="wide">{e(label)}{current}<input type="file" id="f-{name}" name="{name}" accept="image/*"></label>'
    if typ == "isbn":
        from .books import isbn_input
        return isbn_input(v)
    if typ == "who":
        names = PEOPLE + ([v] if v and v not in PEOPLE else [])
        options = '<option value="">Shared</option>' + "".join(f'<option{" selected" if n == v else ""}>{e(n)}</option>' for n in names)
        return f'<label>{e(label)}<select name="{name}">{options}</select></label>'
    if typ == "kit":
        return (f'<label>{e(label)}<input name="{name}" list="kits" value="{e(str(v))}" required></label>'
                '<datalist id="kits">' + "".join(f'<option value="{e(k)}">' for k in KIT_NAMES) + '</datalist>')
    if typ == "range":
        val = v or 5
        return (f'<label class="wide">{e(label)} <output>{val}</output><input type="range" min="1" max="10" name="{name}" value="{val}" '
                'oninput="this.previousElementSibling.value=this.value"></label>')
    if typ == "money":
        shown = f"{v:.2f}".replace(".", ",") if isinstance(v, (int, float)) else v
        return f'<label>{e(label)}<input name="{name}" inputmode="decimal" value="{e(str(shown))}"></label>'
    kind = {"date": "date", "int": "number", "url": "url"}.get(typ, "text")
    wide = " class=\"wide\"" if typ in ("url",) or name in ("title", "name", "merchant", "next", "note") else ""
    req = " required" if name == "name" and label == "Project name" else ""
    return f'<label{wide}>{e(label)}<input type="{kind}" id="f-{name}" name="{name}" value="{e(str(v))}"{req}></label>'


def item_form(kind, item=None, prefill=None, inbox_id=None, only=None):
    meta = S.KINDS[kind]
    values = dict(prefill or {})
    if item:
        values.update(item)
    if not item and kind == "receipts":
        values.setdefault("date", date.today().isoformat())
    if not item and kind == "inventory":
        values.setdefault("bought_on", date.today().isoformat())
    fields = [f for f in meta["fields"] if only is None or f[0] in only]
    inputs = "".join(field_input(n, l, t, o, values.get(n), values) for n, l, t, o in fields)
    if not item and only is None and kind in ("mountaineering", "camping", "snow", "gear", "wishlist"):
        from .links import link_input
        inputs = link_input(kind, values) + inputs
    if kind == "projects" and only is None:
        basics = [f for f in fields if f[0] in S.PROJECT_BASICS]
        rest = [f for f in fields if f[0] not in S.PROJECT_BASICS]
        inputs = ('<h2 class="form-part">The basics</h2>' + "".join(field_input(n, l, t, o, values.get(n), values) for n, l, t, o in basics)
                  + '<h2 class="form-part">The rest</h2>' + "".join(field_input(n, l, t, o, values.get(n), values) for n, l, t, o in rest))
    if any(t in ("steps", "tags", "buy") for _n, _l, t, _o in fields):
        inputs += RECIPE_FORM_JS
    extra = ""
    if kind == "receipts":
        on = (item or {}).get("spending_id") or not item
        extra = f'<label class="check wide"><input type="checkbox" name="add_budget" value="1"{" checked" if on else ""}> Count it in Budget as spending</label>'
    if only is not None:
        hidden_part = '<input type="hidden" name="part" value="basics">'
    else:
        hidden_part = ""
    if kind == "wishlist" and not item:
        extra = '<p class="sub small wide">Paste the product link and leave the rest empty: name, price and picture are filled in from the page.</p>'
    hidden = (f'<input type="hidden" name="id" value="{item["id"]}">' if item else "") + hidden_part
    if inbox_id:
        hidden += f'<input type="hidden" name="inbox_id" value="{inbox_id}">'
    title = f'Edit {meta["one"]}' if item else f'New {meta["one"]}'
    cancel = f'<a class="ghost wide" href="/{kind}">Cancel</a>' if item or kind in RECIPE_LIKE + ("projects",) else ""
    if kind == "projects" and item:
        cancel = f'<a class="ghost wide" href="/projects/{item["id"]}">Cancel</a>'
    if kind == "projects":
        title = "" if item and only is None else "The basics"
    if kind == "projects" and not item:
        extra += '<p class="sub small wide">Start with the basics. Parts, tools, links and notes can be filled in later on the project page.</p>'
    label = ("Create project" if kind == "projects" else "Add") if not item else "Save"
    return (f'<section class="card"><form class="add" method="post" action="/{kind}/save" enctype="multipart/form-data">'
            f'{"<h2>" + title + "</h2>" if title else ""}{hidden}{inputs}{extra}<button>{label}</button>{cancel}</form></section>')


def card(kind, it):
    if kind == "projects":
        return project_card(it)
    meta = S.KINDS[kind]
    title = it.get(meta["title"]) or "(untitled)"
    href = f"/{kind}/{it['id']}" if kind in DETAIL_KINDS else f"/{kind}?edit={it['id']}"
    photo = f'<img src="{media_url(it["photo"])}" alt="" loading="lazy">' if it.get("photo") else ""
    bits, tags = [], []
    if kind == "notes":
        bits.append(e(str(it.get("body", ""))[:180]))
        tags = [it.get("category", "")] + (["pinned"] if it.get("pinned") else [])
    elif kind == "receipts":
        bits.append(f'<b>{eur(it.get("total") or 0)}</b> · {fmt_date(it.get("date"))}')
        tags = [it.get("category", ""), it.get("payment", "")]
    elif kind == "wishlist":
        d = it.get("desire") or 0
        bits.append(f'<b>{eur(it["price"]) if it.get("price") is not None else "no price"}</b>'
                    f'{" · " + e(it["store"]) if it.get("store") else ""}')
        bits.append(f'<span class="desire" title="{d}/10">{"●" * d}<i>{"●" * (10 - d)}</i></span>')
        tags = ([it["who"] + "\u2019s wish"] if it.get("who") else []) + [it.get("status", "wanted")]
    elif kind == "inventory":
        bits.append(" · ".join(e(str(x)) for x in (it.get("maker"), it.get("model")) if x))
        if it.get("price") is not None:
            bits.append(eur(it["price"]) + (f' · {e(it["location"])}' if it.get("location") else ""))
        if it.get("ip") or it.get("mac"):
            bits.append(" · ".join(e(str(x)) for x in (it.get("ip"), it.get("mac")) if x))
        bits.append(cheapest(it))
        tags = [it.get("type", ""), it.get("category", "")] + S.split_tags(it.get("tags"))[:2]
    elif kind in RECIPE_LIKE:
        info = [f'{it["minutes"]} min' if it.get("minutes") else "", f'{it["servings"]} servings' if it.get("servings") else "",
                it.get("spirit", "") if kind == "cocktails" else "", it.get("glass", "")]
        bits.append(" · ".join(e(str(x)) for x in info if x))
        tags = S.split_tags(it.get("tags"))[:3]
    elif kind == "books":
        bits.append(" · ".join(e(str(x)) for x in (it.get("author"), it.get("year")) if x))
        bits.append(eur(it["price"]) if it.get("price") is not None else cheapest(it))
        tags = [it.get("category", "")] + S.split_tags(it.get("tags"))[:2]
    elif kind in S.GEAR_KINDS:
        bits.append(" · ".join(x for x in [e(it.get("brand") or ""), f'{it["qty"]}×' if (it.get("qty") or 1) > 1 else "",
                                           eur(it["price"]) if it.get("price") is not None else "",
                                           f'{it["weight"]} g' if it.get("weight") else ""] if x))
        bits.append(cheapest(it))
        tags = [it.get("category", "")] + S.split_tags(it.get("tags"))[:2]
    elif kind == "projects":
        if it.get("next"):
            bits.append("Next: " + e(it["next"]))
        if it.get("budget") is not None or it.get("spent") is not None:
            bits.append(f'{eur(it.get("spent") or 0)} of {eur(it.get("budget") or 0)}')
        tags = [it.get("status", "idea")]
    tag_html = "".join(f'<span class="tag">{e(t)}</span>' for t in tags if t)
    body = "".join(f"<p>{b}</p>" for b in bits if b)
    return f'<a class="item{" book" if kind == "books" else ""}" href="{href}">{photo}<div><h3>{e(str(title))}</h3>{body}<div class="tags">{tag_html}</div></div></a>'


def cheapest(it):
    priced = [r for r in it.get("buy") or [] if r.get("price") is not None]
    if not priced:
        return ""
    r = min(priced, key=lambda r: r["price"])
    return f'From {eur(r["price"])}' + (f' at {e(r["store"])}' if r.get("store") else "")


def collection_page(conn, kind, q, msg=""):
    meta = S.KINDS[kind]
    items = S.list_kind(conn, kind)
    edit = q.get("edit", [""])[0]
    editing = S.get(conn, int(edit)) if edit.isdigit() else None
    prefill, inbox_id = None, q.get("from_inbox", [""])[0]
    if inbox_id.isdigit():
        row = conn.execute("SELECT * FROM inbox WHERE id=?", (int(inbox_id),)).fetchone()
        if row:
            prefill = inbox_prefill(row, kind)
    else:
        inbox_id = None
    if not prefill and q.get("link", [""])[0]:  # sent by the Send to MERKUR browser button
        from . import links
        prefill = links.prefill(kind, q["link"][0])
    tabs, summary = "", ""
    flt = q.get("show", [""])[0]
    if kind == "cocktails":  # My bar: tick the bottles at home, see what you can make
        from . import bar
        if bar.seed(conn):  # the classics go in once, so they can be edited or deleted like any recipe
            items = S.list_kind(conn, kind)
        if flt in ("bar", "photos"):
            return bar.bar_page(conn, q, msg)
        prefill = prefill or bar.classic_prefill(q.get("classic", [""])[0])
    if kind in S.BELONGING_KINDS:  # offer what this tab already uses while typing
        TAG_NAMES[:] = sorted(S.split_tags(", ".join(it.get("tags") or "" for it in items)), key=str.lower)
        CATEGORY_NAMES[:] = sorted({it["category"] for it in items if it.get("category")}, key=str.lower)
    if kind == "notes":
        items.sort(key=lambda it: not it.get("pinned"))
    elif kind == "receipts":
        items.sort(key=lambda it: it.get("date") or "", reverse=True)
        months = {}
        for it in items:
            m = (it.get("date") or "")[:7]
            months[m] = months.get(m, 0) + (it.get("total") or 0)
        summary = "".join(f'<li><span>{datetime.strptime(m, "%Y-%m").strftime("%B %Y") if m else "No date"}</span><b>{eur(v)}</b></li>'
                          for m, v in sorted(months.items(), reverse=True)[:6])
        summary = f'<section class="card"><h2>Receipts per month</h2><ul class="cats">{summary}</ul></section>' if summary else ""
    elif kind == "wishlist":
        opts = ["wanted", "waiting for sale", "bought", "dropped"]
        flt = flt if flt in opts + ["all"] else "wanted"
        PEOPLE[:] = [n for _i, n in people(conn)]
        who = q.get("who", [""])[0]
        who = who if who in PEOPLE + ["shared"] else ""
        keep = "&who=" + quote(who) if who else ""
        tabs = '<nav class="tabs">' + "".join(f'<a href="/wishlist?show={quote(n)}{keep}" class="{"on" if n == flt else ""}">{e(n)}</a>'
                                              for n in opts + ["all"]) + "</nav>"
        if len(PEOPLE) > 1:  # whose wishes: gift ideas for each other
            tabs += '<nav class="tabs">' + "".join(
                f'<a href="/wishlist?show={quote(flt)}{"&who=" + quote(n) if n else ""}" class="{"on" if n == who else ""}">{e(label)}</a>'
                for n, label in [("", "Everyone")] + [(p, p) for p in PEOPLE] + [("shared", "Shared")]) + "</nav>"
        if not editing:
            prefill = dict(prefill or {})
            prefill.setdefault("who", who if who in PEOPLE else me(conn))
        if flt != "all":
            items = [it for it in items if (it.get("status") or "wanted") == flt]
        if who:
            items = [it for it in items if (it.get("who") or "shared") == who]
        items.sort(key=lambda it: -(it.get("desire") or 0))
        total = sum(it.get("price") or 0 for it in items)
        summary = f'<p class="sub">{len(items)} item{"" if len(items) == 1 else "s"} · {eur(total)} in total</p>'
        here = f"/wishlist?show={quote(flt)}{keep}"
        return wish_page(conn, items, here, tabs, summary, editing, prefill, inbox_id, msg, q.get("new", [""])[0] == "1")
    elif kind == "inventory":
        types = S.KINDS["inventory"]["fields"][1][3]
        flt = flt if flt in types else "all"
        tabs = tab_bar(kind, ["all"] + types, flt)
        if flt != "all":
            items = [it for it in items if it.get("type") == flt]
            if not editing:
                prefill = dict(prefill or {}, type=flt)
        return tech_page(conn, items, flt, tabs, editing, prefill, inbox_id, msg, q.get("new", [""])[0] == "1")
    elif kind in RECIPE_LIKE:
        items.sort(key=lambda it: str(it.get("title", "")).lower())
        used = S.split_tags(", ".join(it.get("tags") or "" for k in RECIPE_LIKE for it in S.list_kind(conn, k)))
        TAG_NAMES[:] = sorted(used, key=str.lower)
    elif kind == "books":  # a gallery of covers, see books.py
        from .books import books_page
        return books_page(conn, items, q, editing, prefill, inbox_id, msg)
    elif kind in S.GEAR_KINDS:
        return gear_page(conn, kind, items, flt, editing, prefill, inbox_id, msg, q.get("new", [""])[0] == "1", q.get("who", [""])[0])
    elif kind == "todo":
        return todo_page(conn, items, editing, prefill, inbox_id, msg)
    elif kind == "groceries":
        return groceries_page(conn, items, editing, prefill, inbox_id, msg)
    elif kind == "projects":
        return projects_page(conn, items, editing, q, msg, prefill, inbox_id)
    grid = "".join(card(kind, it) for it in items) or f'<p class="sub">No {meta["label"].lower()} yet. Add one on the left, or drop anything in the Inbox.</p>'
    right = summary + tabs + f'<section class="grid">{grid}</section>'
    if kind in RECIPE_LIKE and not editing and not prefill and q.get("new", [""])[0] != "1":
        # the kitchen shows what is there; the form opens from the button
        new_btn = f'<a class="btn new-btn" href="/{kind}?new=1">+ New {meta["one"]}</a>'
        if not items:
            right = f'<section class="card"><p class="sub">No {meta["label"].lower()} yet. Tap New {meta["one"]}, or drop a link or photo in the Inbox.</p></section>'
        if kind == "cocktails":
            from .bar import tabs_html
            right = tabs_html("all") + right
        return page(kind, meta["label"], header(meta["label"], new_btn) + flash(msg) + right)
    left = item_form(kind, editing, prefill, inbox_id)
    if editing:
        left += del_form(f"/{kind}/delete", editing["id"], meta["one"])
    return page(kind, meta["label"], header(meta["label"]) + flash(msg) + cols(left, right))


def gear_tile(conn, kind, it, wanted):
    """A photo with name and price; wanted ones also get Got it and Add to wishlist."""
    title = it.get("name") or "(untitled)"
    pic = (f'<img src="{media_url(it["photo"])}" alt="" loading="lazy">' if it.get("photo")
           else f'<span class="nocover">{e(title)}</span>')
    price = eur(it["price"]) if it.get("price") is not None else cheapest(it)
    qty = f' × {it["qty"]}' if (it.get("qty") or 1) > 1 else ""
    sub = e(it.get("brand") or it.get("maker") or it.get("category") or "")
    if kind in S.GEAR_KINDS and len(PEOPLE) > 1:
        sub += (" · " if sub else "") + e(it.get("who") or "Both")
    btns = ""
    if wanted:
        btns = (f'<div class="tile-btns"><form method="post" action="/{kind}/got"><input type="hidden" name="id" value="{it["id"]}">'
                f'<input type="hidden" name="add_budget" value="1"><button class="got" title="Mark as bought and count it in Budget">Got it</button></form>'
                f'{wish_button(conn, kind, it, gear_url(it)).replace("class=" + chr(34) + "x" + chr(34), "class=" + chr(34) + "got" + chr(34))}</div>')
    return (f'<li class="book-tile gear-tile{" want" if wanted else ""}"><a href="/{kind}/{it["id"]}"><div class="cover">{pic}</div>'
            f'<b>{e(title)}</b>{"<small>" + sub + "</small>" if sub else ""}'
            f'{"<small class=extra>" + price + qty + "</small>" if price else ""}</a>{btns}</li>')


def wish_tile(it):
    """A wish as a photo with name, price, whose wish and how much it is wanted; still-wanted ones on grey with a Bought button."""
    title = it.get("name") or "(untitled)"
    pic = (f'<img src="{media_url(it["photo"])}" alt="" loading="lazy">' if it.get("photo")
           else f'<span class="nocover">{e(title)}</span>')
    st = it.get("status") or "wanted"
    wanted = st in ("wanted", "waiting for sale")
    d = it.get("desire") or 0
    sub = " · ".join(e(x) for x in ((it["who"] + "\u2019s wish") if it.get("who") else "", it.get("store") or "",
                                     st if st != "wanted" else "") if x)
    price = eur(it["price"]) if it.get("price") is not None else ""
    btn = (f'<div class="tile-btns"><form method="post" action="/wishlist/bought"><input type="hidden" name="id" value="{it["id"]}">'
           f'<input type="hidden" name="add_budget" value="1"><button class="got" title="Mark as bought and count it in Budget">Bought</button></form></div>'
           if wanted else "")
    return (f'<li class="book-tile gear-tile{" want" if wanted else ""}"><a href="/wishlist?edit={it["id"]}"><div class="cover">{pic}</div>'
            f'<b>{e(title)}</b>{"<small>" + sub + "</small>" if sub else ""}'
            f'<small class="extra">{price}{" " if price else ""}<span class="desire" title="{d}/10">{"●" * d}<i>{"●" * (10 - d)}</i></span></small>'
            f'</a>{btn}</li>')


def wish_page(conn, items, here, tabs, summary, editing, prefill, inbox_id, msg, new=False):
    """The wishlist as a photo gallery like the gear pages; the form opens from + New wish, a tile, the Inbox or a link import."""
    tiles = "".join(wish_tile(it) for it in items) or '<li class="empty"><small>Nothing here yet.</small></li>'
    shelves = f'<section class="card"><ul class="shelf gear-shelf">{tiles}</ul></section>'
    form = ""
    if editing or inbox_id or new or (prefill and set(prefill) - {"who"}):
        f = item_form("wishlist", editing, prefill, inbox_id)
        if not editing:
            f = f.replace("</form>", f'<a class="ghost wide" href="{e(here)}">Cancel</a></form>', 1)
        else:
            if (editing.get("status") or "wanted") in ("wanted", "waiting for sale"):
                f += (f'<form method="post" action="/wishlist/bought"><input type="hidden" name="id" value="{editing["id"]}">'
                      '<input type="hidden" name="add_budget" value="1"><button class="x">Bought it</button></form>')
            f += del_form("/wishlist/delete", editing["id"], "wish")
        form = f'<div class="book-form">{f}</div>'
    new_btn = f'<a class="btn new-btn" href="{e(here)}&new=1">+ New wish</a>'
    return page("wishlist", "Wishlist", header("Wishlist", new_btn) + flash(msg) + tabs + form + summary + shelves)


def tech_page(conn, items, flt, tabs, editing, prefill, inbox_id, msg, new=False):
    """Tech as one photo gallery like the gear pages: devices still to buy sit on a grey tile."""
    items = sorted(items, key=lambda it: str(it.get("name", "")).lower())
    owned = [it for it in items if it.get("status") != "want"]
    want = [it for it in items if it.get("status") == "want"]
    summary = (f'<p class="sub">{len(owned)} device{"" if len(owned) == 1 else "s"} · worth {eur(sum(it.get("price") or 0 for it in owned))} when bought'
               f'{f" · {len(want)} still to buy" if want else ""}</p>')
    tiles = "".join(gear_tile(conn, "inventory", it, it.get("status") == "want") for it in items) or '<li class="empty"><small>Nothing here yet.</small></li>'
    key = '<p class="gear-key"><span></span>Grey: still to buy</p>' if want else ""
    shelves = f'<section class="card">{key}<ul class="shelf gear-shelf">{tiles}</ul></section>'
    here = "/inventory" + (f"?show={quote(flt)}" if flt != "all" else "")
    form = ""
    if editing or inbox_id or new or (prefill and set(prefill) - {"type"}):
        f = item_form("inventory", editing, prefill, inbox_id)
        if not editing:
            f = f.replace("</form>", f'<a class="ghost wide" href="{e(here)}">Cancel</a></form>', 1)
        else:
            f += del_form("/inventory/delete", editing["id"], S.KINDS["inventory"]["one"])
        form = f'<div class="book-form">{f}</div>'
    new_btn = f'<a class="btn new-btn" href="{e(here)}{"&" if "?" in here else "?"}new=1">+ New device</a>'
    return page("inventory", "Tech", header("Tech", new_btn) + flash(msg) + tabs + form + summary + shelves)


def gear_page(conn, kind, items, kit, editing, prefill, inbox_id, msg, new=False, who=""):
    """Want to buy and Have, as photo galleries. Mountaineering and Camping are one list each; EDC gets a tab per named list
    once there is more than one. The form opens from + New item, Edit, the Inbox or the Send to MERKUR button."""
    label, tabs = S.KINDS[kind]["label"], ""
    if kind == "gear":
        kits = sorted({it.get("kit") for it in items if it.get("kit")} | set(S.DEFAULT_KITS), key=str.lower)
        KIT_NAMES[:] = kits
        kit = kit if kit in kits else (kits[0] if kits else "")
        tabs = '<nav class="tabs">' + "".join(
            f'<a href="/gear?show={quote(k)}" class="{"on" if k == kit else ""}">{e(k)} '
            f'<small>{sum(1 for it in items if it.get("kit") == k)}</small></a>' for k in kits) + "</nav>" if len(kits) > 1 else ""
        items = [it for it in items if it.get("kit") == kit]
    # whose things: a switch per person; items with nobody set are shared and show for both
    PEOPLE[:] = [n for _i, n in people(conn)]
    who = who if who in PEOPLE else ""
    base = f"/gear?show={quote(kit)}" if kind == "gear" else f"/{kind}?"
    if len(PEOPLE) > 1:
        tabs += '<nav class="tabs">' + "".join(
            f'<a href="{e(base)}{"&" if kind == "gear" else ""}{"who=" + quote(n) if n else ""}" class="{"on" if n == who else ""}">{e(label)} '
            f'<small>{sum(1 for it in items if not n or (it.get("who") or "") in (n, ""))}</small></a>'
            for n, label in [("", "Everyone")] + [(p, p) for p in PEOPLE]) + "</nav>"
    if who:
        items = [it for it in items if (it.get("who") or "") in (who, "")]
    mine = sorted(items, key=lambda it: str(it.get("name", "")).lower())
    have = [it for it in mine if it.get("status") != "want"]
    want = [it for it in mine if it.get("status") == "want"]
    # a wanted item without its own price counts at the cheapest place to buy it
    cost = lambda xs: sum((it.get("price") if it.get("price") is not None else min(
        [r["price"] for r in it.get("buy") or [] if r.get("price") is not None] or [0])) * (it.get("qty") or 1) for it in xs)
    grams = sum((it.get("weight") or 0) * (it.get("qty") or 1) for it in have)
    summary = spend_card(have, want, cost, grams)
    # one gallery: the ones still to buy sit on a grey tile
    tiles = "".join(gear_tile(conn, kind, it, it.get("status") == "want") for it in mine) or '<li class="empty"><small>Nothing here yet.</small></li>'
    key = '<p class="gear-key"><span></span>Grey: still to buy</p>' if want else ""
    shelves = f'<section class="card">{key}<ul class="shelf gear-shelf">{tiles}</ul></section>'
    here = f"/gear?show={quote(kit)}" if kind == "gear" else f"/{kind}"
    if who:
        here += ("&" if "?" in here else "?") + "who=" + quote(who)
    form = ""
    if editing or prefill or inbox_id or new:
        pre = dict(prefill or {})
        if not editing and kind == "gear":
            pre.setdefault("kit", kit)
        if not editing:
            pre.setdefault("who", who or me(conn))
        f = item_form(kind, editing, pre, inbox_id)
        if not editing:
            f = f.replace("</form>", f'<a class="ghost wide" href="{e(here)}">Cancel</a></form>', 1)
        else:
            f += del_form(f"/{kind}/delete", editing["id"], S.KINDS[kind]["one"])
        form = f'<div class="book-form">{f}</div>'
    new_btn = f'<a class="btn new-btn" href="{e(here)}{"&" if "?" in here else "?"}new=1">+ New item</a>'
    return page(kind, label, header(label, new_btn) + flash(msg) + tabs + form + list_notes(conn, kind) + summary + shelves)


def list_notes(conn, kind):
    """Notes tagged with the list's name (e.g. 'snow') show on top of that gear list, folded, so a plan sits next to its gear.
    '## ' lines become headings and '- ' lines bullets."""
    notes = [n for n in S.list_kind(conn, "notes") if kind in [t.lower() for t in S.split_tags(n.get("tags"))]]
    out = ""
    for n in sorted(notes, key=lambda n: (not n.get("pinned"), str(n.get("title", "")).lower())):
        html, bullets = "", []
        for line in str(n.get("body") or "").splitlines() + [""]:
            line = line.strip()
            if line.startswith("- "):
                bullets.append(f"<li>{e(line[2:])}</li>")
                continue
            if bullets:
                html, bullets = html + "<ul>" + "".join(bullets) + "</ul>", []
            if line.startswith("## "):
                html += f"<h3>{e(line[3:])}</h3>"
            elif line:
                html += f"<p>{e(line)}</p>"
        out += (f'<details class="card list-note"><summary><h2>{e(n.get("title") or "Note")}</h2>'
                f'<a class="ghost" href="/notes/{n["id"]}">Open</a></summary>{html}</details>')
    return out


def spend_card(have, want, cost, grams):
    """What the things in this list cost: spent on what is owned, what is still to buy, and where the money went."""
    spent, todo = cost(have), cost(want)
    pct = round(100 * spent / (spent + todo)) if spent + todo else 0
    by_cat = {}
    for it in have:
        c = it.get("category") or "Other"
        by_cat[c] = by_cat.get(c, 0) + cost([it])
    top = sorted(((v, k) for k, v in by_cat.items() if v), reverse=True)
    cats = "".join(f'<li><span>{e(k)}</span><b>{eur(v)}</b><i style="width:{round(100 * v / top[0][0])}%"></i></li>'
                   for v, k in top[:6])
    more = f'<li class="more"><span>{len(top) - 6} more categories</span><b>{eur(sum(v for v, _k in top[6:]))}</b></li>' if len(top) > 6 else ""
    kg = f' · {grams / 1000:.1f} kg'.replace(".", ",") if grams else ""
    return (f'<section class="card spend"><div class="spend-nums">'
            f'<div><small>Spent</small><strong>{eur(spent)}</strong><small>{len(have)} owned{kg}</small></div>'
            f'<div><small>Still to buy</small><strong class="todo">{eur(todo)}</strong><small>{len(want)} on the list</small></div></div>'
            f'<div class="spend-bar" title="{pct}% bought"><i style="width:{pct}%"></i></div>'
            f'<p class="sub small">{pct}% of everything on this list is bought</p>'
            + (f'<ul class="spend-cats">{cats}{more}</ul>' if cats else "") + '</section>')


def entry_row(conn, kind, it, wanted):
    """One item in a Have or Want to buy list; wanted ones get Add to wishlist and Got it."""
    btns = ""
    if wanted:
        btns = (f'<div class="row-btns">{wish_button(conn, kind, it, gear_url(it))}'
                f'<form method="post" action="/{kind}/got"><input type="hidden" name="id" value="{it["id"]}">'
                f'<input type="hidden" name="add_budget" value="1"><button class="x" title="Mark as bought and count it in Budget">Got it</button></form></div>')
    return f'<li><div>{card(kind, it).replace(chr(60) + "a class=" + chr(34) + "item", chr(60) + "a class=" + chr(34) + "item flat")}</div>{btns}</li>'


def wish_button(conn, kind, it, back):
    w = S.get(conn, it["wish_id"]) if it.get("wish_id") else None
    if w and w["kind"] == "wishlist":
        return f'<a class="x" href="/wishlist?edit={w["id"]}" title="Open it on the Wishlist">On wishlist ✓</a>'
    return (f'<form method="post" action="/{kind}/wish"><input type="hidden" name="id" value="{it["id"]}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
            f'<button class="x" title="Put it on your wishlist, so others can see it as a gift idea">Add to wishlist</button></form>')


def add_to_wishlist(conn, item_id):
    """A wanted gear, tech or book item copied to the Wishlist as the logged-in person's wish (gift ideas). Returns (wish id, new?)."""
    it = S.get(conn, item_id)
    if not it or it["kind"] not in S.BELONGING_KINDS:
        return None, False
    old = S.get(conn, it["wish_id"]) if it.get("wish_id") else None
    if old and old["kind"] == "wishlist":
        return old["id"], False
    buy = sorted(it.get("buy") or [], key=lambda r: r.get("price") if r.get("price") is not None else 1e12)
    best = next((r for r in buy if r.get("url")), buy[0] if buy else {})
    store = best.get("store") or (re.sub(r"^https?://(www\.)?", "", best["url"]).split("/")[0] if best.get("url") else None)
    wish = {"name": it.get("name") or "(untitled)", "url": best.get("url"),
            "price": it.get("price") if it.get("price") is not None else best.get("price"),
            "desire": 5, "store": store, "category": WISH_CATEGORY.get(it["kind"], "hobby"), "status": "wanted",
            "photo": it.get("photo"), "who": me(conn), "note": "From " + S.KINDS[it["kind"]]["label"],
            "source": f'{it["kind"]}:{it["id"]}'}
    wid = S.create(conn, "wishlist", {k: v for k, v in wish.items() if v not in (None, "")})
    S.update(conn, it["id"], dict(data_of(it), wish_id=wid))
    return wid, True


def check_form(kind, it, field):
    on = bool(it.get(field))
    return (f'<form method="post" action="/{kind}/toggle"><input type="hidden" name="id" value="{it["id"]}">'
            f'<button class="tick{" on" if on else ""}" aria-label="{"Undo" if on else "Tick"}"></button></form>')


def list_row(kind, it, field, sub=""):
    title = S.KINDS[kind]["title"]
    done = " done" if it.get(field) else ""
    return (f'<li class="check-row{done}">{check_form(kind, it, field)}'
            f'<a href="/{kind}?edit={it["id"]}"><span>{e(str(it.get(title) or ""))}</span>{sub}</a></li>')


def quick_add(kind, fields_html, placeholder):
    return (f'<section class="card"><form class="quick" method="post" action="/{kind}/save">'
            f'<input name="{S.KINDS[kind]["title"]}" placeholder="{placeholder}" required autofocus>{fields_html}'
            '<button>Add</button></form></section>')


def todo_page(conn, items, editing, prefill, inbox_id, msg):
    today = date.today().isoformat()
    open_ = [it for it in items if not it.get("done")]
    done = sorted([it for it in items if it.get("done")], key=lambda it: it["updated_at"], reverse=True)
    rank = {"high": 0, "normal": 1, "low": 2}
    open_.sort(key=lambda it: (it.get("due") or "9999", rank.get(it.get("priority"), 1), it["id"]))

    def sub(it):
        bits = []
        if it.get("due"):
            cls = "late" if it["due"] < today else ("today" if it["due"] == today else "")
            label = "today" if it["due"] == today else fmt_date(it["due"])
            bits.append(f'<em class="{cls}">{label}</em>')
        if it.get("priority") == "high":
            bits.append('<em class="late">high</em>')
        if it.get("area"):
            bits.append(f'<em>{e(it["area"])}</em>')
        return f'<small>{" · ".join(bits)}</small>' if bits else ""

    late = sum(1 for it in open_ if it.get("due") and it["due"] < today)
    quick = quick_add("todo", '<input type="date" name="due" title="Due"><select name="priority"><option>normal</option><option>high</option><option>low</option></select>',
                      "What needs doing?")
    lists = (f'<section class="card"><h2>To do · {len(open_)}{f" · {late} late" if late else ""}</h2><ul class="checklist">'
             + ("".join(list_row("todo", it, "done", sub(it)) for it in open_) or '<li class="empty">All done.</li>') + "</ul></section>")
    if done:
        lists += (f'<section class="card"><div class="row-head"><h2>Done · {len(done)}</h2>'
                  '<form method="post" action="/todo/clear"><button class="x" onclick="return confirm(\'Remove all done tasks?\')">Clear done</button></form></div>'
                  '<ul class="checklist">' + "".join(list_row("todo", it, "done") for it in done[:30]) + "</ul></section>")
    body = header("To Do") + flash(msg)
    if editing or prefill:
        left = item_form("todo", editing, prefill, inbox_id) + (del_form("/todo/delete", editing["id"], "task") if editing else "")
        return page("todo", "To Do", body + cols(left, lists))
    return page("todo", "To Do", body + '<div class="narrow">' + quick + lists + "</div>")


def groceries_page(conn, items, editing, prefill, inbox_id, msg):
    cats = S.GROCERY_CATEGORIES
    need = [it for it in items if not it.get("bought")]
    got = [it for it in items if it.get("bought")]
    opts = '<option value="">category: auto</option>' + "".join(f"<option>{e(c)}</option>" for c in cats)
    quick = quick_add("groceries", f'<input name="qty" placeholder="How much" class="qty"><select name="category">{opts}</select>',
                      "Add to the list, e.g. milk")
    groups = ""
    for c in cats:
        mine = sorted([it for it in need if (it.get("category") or "other") == c], key=lambda it: str(it.get("name", "")).lower())
        if mine:
            groups += (f'<section class="card"><h2>{e(c.capitalize())} · {len(mine)}</h2><ul class="checklist">'
                       + "".join(list_row("groceries", it, "bought", f'<small>{e(it["qty"])}</small>' if it.get("qty") else "") for it in mine)
                       + "</ul></section>")
    if not groups:
        groups = '<section class="card"><p class="sub">The list is empty.</p></section>'
    if got:
        groups += ('<section class="card"><div class="row-head"><h2>In the basket · ' + str(len(got)) + '</h2>'
                   '<form method="post" action="/groceries/clear"><button class="x">Clear basket</button></form></div><ul class="checklist">'
                   + "".join(list_row("groceries", it, "bought") for it in got) + "</ul></section>")
    body = header("Groceries") + flash(msg)
    if editing or prefill:
        left = item_form("groceries", editing, prefill, inbox_id) + (del_form("/groceries/delete", editing["id"], "item") if editing else "")
        return page("groceries", "Groceries", body + cols(left, groups))
    return page("groceries", "Groceries", body + '<div class="narrow">' + quick + '<div class="cat-grid">' + groups + "</div></div>")


def toggle_item(conn, kind, item_id):
    field = {"todo": "done", "groceries": "bought"}[kind]
    it = S.get(conn, item_id)
    if not it or it["kind"] != kind:
        return
    data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
    data[field] = not it.get(field)
    S.update(conn, item_id, data)


def clear_checked(conn, kind):
    field = {"todo": "done", "groceries": "bought"}[kind]
    for it in S.list_kind(conn, kind):
        if it.get(field):
            S.delete(conn, it["id"])


def gear_got(conn, item_id, add_budget):
    it = S.get(conn, item_id)
    if not it or it["kind"] not in S.BELONGING_KINDS:
        return "/gear"
    data = data_of(it)
    data["status"] = "have"
    if it["kind"] == "inventory":
        data["bought_on"] = date.today().isoformat()
    S.update(conn, item_id, data)
    w = S.get(conn, it["wish_id"]) if it.get("wish_id") else None
    if w and w["kind"] == "wishlist":
        S.update(conn, w["id"], dict(data_of(w), status="bought"))
    if add_budget and it.get("price"):
        conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                     (date.today().isoformat(), it["price"] * (it.get("qty") or 1), "other", it.get("name", "Gear")))
    conn.commit()
    return gear_url(it)


def gear_url(it):
    return "/gear?show=" + quote(it.get("kit") or "") if it["kind"] == "gear" else "/" + it["kind"]


def tab_bar(kind, names, active):
    return '<nav class="tabs">' + "".join(
        f'<a href="/{kind}?show={quote(n)}" class="{"on" if n == active else ""}">{e(n)}</a>' for n in names) + "</nav>"


def detail_page(conn, kind, item_id):
    it = S.get(conn, item_id)
    if not it or it["kind"] != kind:
        return None
    meta = S.KINDS[kind]
    title = it.get(meta["title"]) or "(untitled)"
    photo = f'<img class="hero-photo" src="{media_url(it["photo"])}" alt="">' if it.get("photo") else ""
    actions = (f'<div class="actions"><a class="btn" href="/{kind}?edit={it["id"]}">Edit</a>'
               f'{del_form(f"/{kind}/delete", it["id"], meta["one"])}</div>')
    if kind in RECIPE_LIKE:
        base = it.get("servings") or 1
        info = " · ".join(x for x in [f'{it["minutes"]} min' if it.get("minutes") else "", it.get("cuisine", ""),
                                       it.get("oven", ""), it.get("spirit", ""), it.get("glass", ""),
                                       ("garnish: " + it["garnish"]) if it.get("garnish") else ""] if x)
        scale = (f'<label class="scale">Servings <input type="number" min="1" value="{base}" data-base="{base}" '
                 'oninput="scaleIngredients(this)"></label>') if kind != "cocktails" else ""
        ingr = "".join(f'<li data-line="{e(l)}">{e(l)}</li>' for l in lines(it.get("ingredients")))
        infos = it.get("step_info") or []
        steps = "".join(f'<li>{e(l)}{"<p class=step-note>" + e(infos[i]) + "</p>" if i < len(infos) and infos[i] else ""}</li>'
                        for i, l in enumerate(lines(it.get("steps"))))
        src = f'<p><a href="{e(it["source"])}" rel="noreferrer">Source</a></p>' if it.get("source") else ""
        tags = "".join(f'<span class="tag">{e(t)}</span>' for t in S.split_tags(it.get("tags")))
        tags = f'<div class="tags">{tags}</div>' if tags else ""
        top = (f'<section class="card">{photo}{"<p class=sub>" + e(info) + "</p>" if info else ""}{tags}{src}</section>'
               if (photo or info or src or tags) else "")
        left = top + f'<section class="card"><h2>Ingredients</h2>{scale}<ul class="ingredients">{ingr}</ul></section>'
        right = f'<section class="card"><h2>{"Method" if kind == "cocktails" else "Steps"}</h2><ol class="steps">{steps}</ol></section>' + SCALE_JS
        return page(kind, title, header(title) + actions + cols(left, right))
    if kind in S.BELONGING_KINDS:
        return belonging_detail(kind, it, title, photo, actions)
    if kind == "notes":
        body = f'<section class="card note">{photo}{paragraphs(it.get("body"))}<p class="sub small">{e(it.get("category", ""))} {e(it.get("tags", ""))} · updated {e(it["updated_at"][:10])}</p></section>'
        return page(kind, title, header(title) + actions + body)
    return project_detail(conn, it, title, actions)


def days_left(it):
    if not it.get("deadline") or it.get("status") == "done":
        return None
    try:
        return (datetime.strptime(it["deadline"], "%Y-%m-%d").date() - date.today()).days
    except ValueError:
        return None


def when_text(it):
    n = days_left(it)
    if n is None:
        return ""
    if n < 0:
        return f'<em class="late">{-n} day{"" if n == -1 else "s"} late</em>'
    if n == 0:
        return '<em class="today">due today</em>'
    return f'{n} day{"" if n == 1 else "s"} left'


def status_pill(st):
    st = st or "idea"
    return f'<span class="pill st-{st.replace(" ", "-")}">{e(st)}</span>'


def project_card(it):
    title = str(it.get("name") or "(untitled)")
    cover = (f'<img src="{media_url(it["photo"])}" alt="" loading="lazy"{banner_style(it)}>' if it.get("photo")
             else f'<span class="proj-letter">{e(title[:1].upper())}</span>')
    bits = []
    if it.get("description"):
        bits.append(e(str(it["description"])[:140]))
    dates = " · ".join(x for x in ["Target " + fmt_date(it["deadline"]) if it.get("deadline") else "", when_text(it)] if x)
    if dates:
        bits.append(dates)
    if it.get("budget") is not None:
        bits.append(f'{eur(it.get("spent") or 0)} of {eur(it["budget"])}')
    tags = [it.get("category", "")] + (["high priority"] if it.get("priority") == "high" else [])
    tag_html = status_pill(it.get("status")) + "".join(f'<span class="tag">{e(t)}</span>' for t in tags if t)
    body = "".join(f"<p>{b}</p>" for b in bits)
    return (f'<a class="item proj-card" href="/projects/{it["id"]}"><figure class="proj-cover">{cover}</figure>'
            f'<div><h3>{e(title)}</h3>{body}<div class="tags">{tag_html}</div></div></a>')


def projects_page(conn, items, editing, q, msg, prefill=None, inbox_id=None):
    """The list, grouped by status, with New project on top. New asks only the basics; the rest is filled in on the project page."""
    CATEGORY_NAMES[:] = sorted({it["category"] for it in items if it.get("category")}, key=str.lower)
    TAG_NAMES[:] = sorted(S.split_tags(", ".join(it.get("tags") or "" for it in items)), key=str.lower)
    if editing or prefill:
        only = S.PROJECT_BASICS if q.get("part", [""])[0] == "basics" else None
        form = item_form("projects", editing, prefill, inbox_id, only=only)
        title = "Edit " + str(editing.get("name") or "project") if editing else "New project"
        return page("projects", title, header(title) + flash(msg) + f'<div class="narrow">{form}</div>')
    if q.get("new", [""])[0] == "1":
        form = item_form("projects", None, {"status": "planning", "start": date.today().isoformat()}, only=S.PROJECT_BASICS)
        return page("projects", "New project", header("New project") + f'<div class="narrow">{form}</div>')
    new_btn = '<a class="btn new-btn" href="/projects?new=1">+ New project</a>'
    if not items:
        empty = '<section class="card"><p class="sub">No projects yet. Tap New project to start one, or drop an idea in the Inbox.</p></section>'
        return page("projects", "Projects", header("Projects", new_btn) + flash(msg) + empty)
    groups, late = "", 0
    for st in PROJECT_ORDER + ["other"]:
        mine = [it for it in items if (it.get("status") or "idea") == st or (st == "other" and it.get("status") not in PROJECT_ORDER and it.get("status"))]
        if not mine:
            continue
        mine.sort(key=lambda it: (it.get("deadline") or "9999", str(it.get("name", "")).lower()))
        late += sum(1 for it in mine if (days_left(it) or 0) < 0)
        groups += (f'<section class="proj-group"><h2>{e(st.capitalize())} · {len(mine)}</h2>'
                   f'<section class="grid proj-grid">{"".join(project_card(it) for it in mine)}</section></section>')
    active = sum(1 for it in items if it.get("status") == "in progress")
    summary = (f'<p class="sub">{len(items)} project{"" if len(items) == 1 else "s"} · {active} in progress'
               f'{f" · <span class=late-txt>{late} late</span>" if late else ""}</p>')
    return page("projects", "Projects", header("Projects", new_btn) + flash(msg) + summary + groups)


def project_detail(conn, it, title, actions):
    """A big banner photo, the name in large letters under it, then everything known about the project."""
    pid = it["id"]
    if it.get("photo"):
        art = f'<img src="{media_url(it["photo"])}" alt=""{banner_style(it)}>'
    else:
        art = '<label for="banner-file" class="banner-empty"><span>+ Add a banner photo</span></label>'
    remove = (f'<button class="banner-btn" formaction="/projects/banner/remove" '
              'onclick="return confirm(\'Remove the banner photo?\')">Remove</button>') if it.get("photo") else ""
    banner = (f'<section class="banner{"" if it.get("photo") else " none"}">{art}'
              f'<form class="banner-tools" method="post" action="/projects/banner" enctype="multipart/form-data">'
              f'<input type="hidden" name="id" value="{pid}">'
              f'<input type="file" id="banner-file" name="photo" accept="image/*" hidden onchange="this.form.submit()">'
              f'<label for="banner-file" class="banner-btn">{"Change banner" if it.get("photo") else "Add banner"}</label>{remove}</form>'
              + (f'<form class="banner-pos" method="post" action="/projects/banner/pos"><input type="hidden" name="id" value="{pid}">'
                 f'<input type="hidden" name="pos" value="{banner_y(it)}"><button type="button" class="banner-btn" data-act="start">Reposition</button>'
                 '<span class="banner-hint">Drag the photo up or down</span><button type="button" class="banner-btn" data-act="cancel">Cancel</button>'
                 '<button class="banner-btn save">Save</button></form>' + BANNER_JS if it.get("photo") else "") + '</section>')
    meta = [status_pill(it.get("status"))]
    if it.get("category"):
        meta.append(f'<span class="tag">{e(it["category"])}</span>')
    if it.get("priority") == "high":
        meta.append('<span class="pill st-high">high priority</span>')
    if when_text(it):
        meta.append(f'<span class="when">{when_text(it)}</span>')
    back = '<a class="btn ghost" href="/projects">Back to Projects</a>'
    head = (f'<section class="proj-head"><h1 class="proj-name">{e(title)}</h1><div class="proj-meta">{"".join(meta)}</div>'
            + actions.replace('<div class="actions">', '<div class="actions">' + back, 1) + "</section>")

    fill = lambda name: f"/projects?edit={pid}#f-{name}"
    facts = []
    for n, label in (("start", "Started"), ("deadline", "Target")):
        if it.get(n):
            facts.append(f'<li><span>{label}</span><b>{fmt_date(it[n])}</b></li>')
    timeline = ""
    if it.get("start") and it.get("deadline"):
        try:
            a = datetime.strptime(it["start"], "%Y-%m-%d").date()
            b = datetime.strptime(it["deadline"], "%Y-%m-%d").date()
            total = max(1, (b - a).days)
            pct = 100 if it.get("status") == "done" else max(0, min(100, int((date.today() - a).days / total * 100)))
            timeline = f'<div class="bar time"><span style="width:{pct}%"></span></div><p class="sub small">{pct}% of the time used</p>'
        except ValueError:
            pass
    left = ""
    if facts or timeline:
        left += f'<section class="card"><h2>Timeline</h2><ul class="cats">{"".join(facts)}</ul>{timeline}</section>'
    if it.get("budget") is not None or it.get("spent") is not None:
        bud, sp = it.get("budget") or 0, it.get("spent") or 0
        pct = min(100, int(sp / bud * 100)) if bud else 0
        over = " over" if bud and sp > bud else ""
        left += (f'<section class="card"><h2>Money</h2><p class="money{over}"><b>{eur(sp)}</b> spent of {eur(bud)}</p>'
                 f'<div class="bar{over}"><span style="width:{pct}%"></span></div></section>')
    if it.get("next"):
        left += f'<section class="card next"><h2>Next step</h2><p>{e(it["next"])}</p></section>'
    tags = "".join(f'<span class="tag">{e(t)}</span>' for t in S.split_tags(it.get("tags")))
    if tags:
        left += f'<section class="card"><h2>Tags</h2><div class="tags">{tags}</div></section>'

    right, missing = "", []
    labels = {"description": "Description", "notes": "Notes and progress", "parts": "Parts and materials", "tools": "Tools", "links": "Links"}
    for name in ("description", "notes", "parts", "tools", "links"):
        if name in ("parts", "links") and it.get("items"):
            continue  # shown as the parts list below
        if not it.get(name):
            missing.append((name, labels[name]))
            continue
        if name in ("description", "notes"):
            inner = paragraphs(it[name])
        elif name == "links":
            inner = "<ul>" + "".join(f'<li><a href="{e(l)}" rel="noreferrer" target="_blank">{e(l)}</a></li>' for l in lines(it[name])) + "</ul>"
        else:
            inner = '<ul class="checks">' + "".join(f"<li>{e(l)}</li>" for l in lines(it[name])) + "</ul>"
        right += f'<section class="card"><h2>{labels[name]}</h2>{inner}</section>'
    for name, label in (("next", "Next step"), ("spent", "Spent so far"), ("tags", "Tags"), ("drive", "Drive folder link")):
        if it.get(name) in (None, ""):
            missing.append((name, label))
    if missing:
        chips = "".join(f'<a class="fill" href="{fill(n)}">+ {e(l)}</a>' for n, l in missing)
        right += f'<section class="card"><h2>Fill in the rest</h2><div class="fills">{chips}</div></section>'
    body = banner + head + (cols(left, right) if left else f'<div class="narrow">{right}</div>') + parts_list(it) + project_albums(it) + project_gallery(it)
    return page("projects", title, body)


PART_STATUS = {"bought": "", "planned": "Planned", "later": "Later"}


def parts_list(it):
    """The project's parts as rows: photo on the left, name, short description and the shop link small, price on the right; grouped with subtotals."""
    rows = [r for r in it.get("items") or [] if isinstance(r, dict) and r.get("name")]
    if not rows:
        return ""
    album_count = {a: sum(1 for p in gallery_items(it) if p.get("album") in (a,) or str(p.get("album") or "").startswith(a + " / "))
                   for a in album_names(it)}
    groups, order = {}, []
    for r in rows:
        g = r.get("group") or "Parts"
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(r)

    def cost(r):  # price is what the whole row cost (all of its qty)
        try:
            return float(r.get("price") or 0)
        except (TypeError, ValueError):
            return 0.0

    def row(r):
        pic = (f'<img src="{media_url(r["photo"])}" alt="" loading="lazy">' if r.get("photo")
               else f'<span class="part-letter">{e(r["name"][:1].upper())}</span>')
        link = ""
        if r.get("url"):
            host = re.sub(r"^www\.", "", urlparse(r["url"]).netloc)
            link = f'<a class="part-link" href="{e(r["url"])}" target="_blank" rel="noreferrer">{e(host)}{" · " + e(r["ref"]) if r.get("ref") else ""}</a>'
        elif r.get("ref"):
            link = f'<span class="part-link">{e(r["ref"])}</span>'
        st = PART_STATUS.get(r.get("status") or "bought", "")
        pill = f' <span class="pill part-st">{st}</span>' if st else ""
        qty = f'<span class="part-qty">{r["qty"]}×</span> ' if (r.get("qty") or 1) > 1 else ""
        price = f'<b>{eur(cost(r))}</b>' if r.get("price") not in (None, "") else f'<span class="sub small">{e(r.get("price_note") or "no price")}</span>'
        desc = f'<p class="part-desc">{e(r["desc"])}</p>' if r.get("desc") else ""
        n = album_count.get(r.get("album") or "")
        if n is not None:
            link += f'<a class="part-album" href="#{album_id(r["album"])}">Photos · {n}</a>'
        cls = " later" if st else ""
        fig = "" if r.get("photo") else ' class="empty"'
        return (f'<li class="part{cls}"><figure{fig}>{pic}</figure><div class="part-main"><p class="part-name">{qty}{e(r["name"])}{pill}</p>'
                f'{desc}{link}</div><div class="part-price">{price}</div></li>')

    body, bought, planned = "", 0.0, 0.0
    for g in order:
        sub = sum(cost(r) for r in groups[g])
        for r in groups[g]:
            if (r.get("status") or "bought") == "bought":
                bought += cost(r)
            else:
                planned += cost(r)
        body += (f'<section class="part-group"><h3>{e(g)}<span>{eur(sub) if sub else ""}</span></h3>'
                 f'<ul class="parts">{"".join(row(r) for r in groups[g])}</ul></section>')
    foot = f'<p class="parts-total">Bought <b>{eur(bought)}</b>' + (f' · Planned <b>{eur(planned)}</b>' if planned else "") + "</p>"
    return f'<section class="card parts-card"><h2>Parts and materials</h2>{body}{foot}</section>'


PHOTO_STAGES = [("ad", "The ad"), ("start", "Beginning"), ("works", "Works & events"), ("now", "Present"), ("end", "The end")]


def gallery_items(it):
    """Photos as [{file, stage}]; the first ones were saved as bare file names and count as works."""
    stages = dict(PHOTO_STAGES)
    out = []
    for p in it.get("gallery") or []:
        p = {"file": p} if isinstance(p, str) else dict(p)
        if p.get("file"):
            p["stage"] = p.get("stage") if p.get("stage") in stages else "works"
            out.append(p)
    return out


def project_gallery(it):
    """Photos told as a story: the ad (before buying), beginning, works and events, present and the end, with buttons to show one stage."""
    pid, pics = it["id"], [p for p in gallery_items(it) if not p.get("album")]

    def tile(p):
        name = p["file"]
        hidden = f'<input type="hidden" name="id" value="{pid}"><input type="hidden" name="name" value="{e(name)}">'
        move = "".join(f'<option value="{k}"{" selected" if k == p["stage"] else ""}>{e(l)}</option>' for k, l in PHOTO_STAGES)
        return (f'<li>{pic_media(name)}'
                f'<form method="post" action="/projects/photos/banner" class="pic-tools">{hidden}<button class="pic-btn" title="Use as banner">Banner</button>'
                f'<select name="stage" class="pic-btn" title="Move to another stage" onchange="this.form.action=\'/projects/photos/stage\';this.form.submit()">{move}</select>'
                f'<button class="pic-btn" formaction="/projects/photos/remove" onclick="return confirm(\'Remove this photo?\')" title="Remove">×</button></form></li>')
    drive = (f'<a class="btn ghost drive" href="{e(it["drive"])}" target="_blank" rel="noreferrer">Open Drive folder</a>'
             if it.get("drive") else "")
    opts = "".join(f'<option value="{k}"{" selected" if k == "works" else ""}>{e(l)}</option>' for k, l in PHOTO_STAGES)
    add = (f'<form method="post" action="/projects/photos" enctype="multipart/form-data" class="pic-add">'
           f'<input type="hidden" name="id" value="{pid}">'
           f'<label class="pic-into">Add to <select name="stage">{opts}</select></label>'
           '<input type="file" id="photos-file" name="photos" accept="image/*,video/*" multiple hidden onchange="this.form.submit()">'
           '<label for="photos-file" class="btn new-btn">+ Add photos</label></form>')
    count = {k: sum(1 for p in pics if p["stage"] == k) for k, _l in PHOTO_STAGES}
    filters = (f'<nav class="tabs pic-filter"><a href="#photos" data-stage="all" class="on">All <small>{len(pics)}</small></a>'
               + "".join(f'<a href="#photos" data-stage="{k}">{e(l)} <small>{count[k]}</small></a>' for k, l in PHOTO_STAGES) + "</nav>")
    groups = ""
    for k, l in PHOTO_STAGES:
        mine = [p for p in pics if p["stage"] == k]
        inner = (f'<ul class="gallery">{"".join(tile(p) for p in mine)}</ul>' if mine
                 else f'<p class="sub small">No photos in {e(l.lower())} yet. Tap Add photos to add some here.</p>')
        groups += f'<div class="pic-stage{"" if mine else " empty"}" data-stage="{k}"><h3>{e(l)} · {len(mine)}</h3>{inner}</div>'
    empty = '' if pics else '<p class="sub pic-none">No photos yet. Choose a stage, tap Add photos and pick as many as you like at once, from Photos, Files or your Drive folder.</p>'
    return (f'<section class="card photos" id="photos"><div class="row-head"><h2>Photos · {len(pics)}</h2>'
            f'<div class="pic-head">{drive}{add}</div></div>{filters}{empty}<div class="pic-stages">{groups}</div>{GALLERY_JS}</section>')


GALLERY_JS = """<script>
(function(){
  var box = document.currentScript.closest('.photos'), pick = box.querySelector('.pic-add select');
  function show(stage){
    box.querySelectorAll('.pic-filter a').forEach(function(a){ a.classList.toggle('on', a.dataset.stage === stage); });
    box.querySelectorAll('.pic-stage').forEach(function(g){ g.hidden = stage !== 'all' && g.dataset.stage !== stage; });
    box.classList.toggle('one', stage !== 'all');
    if (stage !== 'all') pick.value = stage;  // new photos go to the stage you are looking at
    try { sessionStorage.setItem('merkur-pic-stage', stage); } catch (err) {}
  }
  box.querySelectorAll('.pic-filter a').forEach(function(a){
    a.addEventListener('click', function(ev){ ev.preventDefault(); show(a.dataset.stage); });
  });
  var last = null;
  try { last = sessionStorage.getItem('merkur-pic-stage'); } catch (err) {}
  if (last && box.querySelector('.pic-filter a[data-stage="' + last + '"]')) show(last);
})();
</script>"""


VIDEO_EXT = (".mp4", ".m4v", ".mov", ".webm")


def pic_media(name):
    """A gallery tile's picture: a photo that opens big, or a video that plays in place."""
    if name.lower().endswith(VIDEO_EXT):
        return f'<video src="{media_url(name)}#t=0.1" preload="metadata" controls playsinline></video>'
    return f'<a href="{media_url(name)}" target="_blank"><img src="{media_url(name)}" alt="" loading="lazy"></a>'


def album_cover(name):
    if name.lower().endswith(VIDEO_EXT):
        return f'<video src="{media_url(name)}#t=0.1" preload="metadata" muted playsinline></video>'
    return f'<img src="{media_url(name)}" alt="" loading="lazy">'


def album_names(it):
    """The project's work albums in order, one per job (Suspension, Rear spoiler...)."""
    out = []
    for a in it.get("albums") or []:
        a = re.sub(r"\s+", " ", str(a)).strip()[:60]
        if a and a not in out:
            out.append(a)
    return out


def album_id(name):
    return "album-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "x")


def album_parent(name):
    return name.split(" / ", 1)[0]


def project_albums(it):
    """One folder per job (its parts, the mod and photos or videos of the work), with sub-albums like the folders on the Mac.
    A sub-album is stored as "Parent / Child". Each album opens on tap and has its own Add button."""
    pid, names = it["id"], album_names(it)
    for a in list(names):  # a sub-album always sits in its album
        if " / " in a and album_parent(a) not in names:
            names.insert(names.index(a), album_parent(a))
    pics = [p for p in gallery_items(it) if p.get("album")]
    linked = {}
    for r in it.get("items") or []:
        if isinstance(r, dict) and r.get("album") and r.get("name"):
            linked.setdefault(r["album"], []).append(r["name"])
    parts = {a: (n[0] if len(n) == 1 else f"{len(n)} parts in the list") for a, n in linked.items()}
    label = {a: a.replace(" / ", " › ") for a in names}

    def tile(p, a):
        name = p["file"]
        hidden = f'<input type="hidden" name="id" value="{pid}"><input type="hidden" name="name" value="{e(name)}">'
        move = "".join(f'<option value="{e(x)}"{" selected" if x == a else ""}>{e(label[x])}</option>' for x in names) + '<option value="">Out of albums</option>'
        return (f'<li>{pic_media(name)}'
                f'<form method="post" action="/projects/photos/banner" class="pic-tools">{hidden}<button class="pic-btn" title="Use as banner">Banner</button>'
                f'<select name="album" class="pic-btn" title="Move to another album" onchange="this.form.action=\'/projects/photos/album\';this.form.submit()">{move}</select>'
                f'<button class="pic-btn" formaction="/projects/photos/remove" onclick="return confirm(\'Remove this?\')" title="Remove">×</button></form></li>')

    def block(a, i):
        kids = [x for x in names if " / " in x and album_parent(x) == a] if " / " not in a else []
        mine = [p for p in pics if p["album"] == a]
        every = mine + [p for p in pics if p["album"] in kids]
        cover = album_cover(every[0]["file"]) if every else f'<span class="part-letter">{e(a.rsplit(" / ", 1)[-1][:1].upper())}</span>'
        add = (f'<form method="post" action="/projects/photos" enctype="multipart/form-data" class="pic-add">'
               f'<input type="hidden" name="id" value="{pid}"><input type="hidden" name="album" value="{e(a)}">'
               f'<input type="file" id="album-file-{i}" name="photos" accept="image/*,video/*" multiple hidden onchange="this.form.submit()">'
               f'<label for="album-file-{i}" class="btn new-btn">+ Add photos or videos</label></form>')
        sub = ("" if " / " in a else
               f'<form method="post" action="/projects/albums" class="album-new sub"><input type="hidden" name="id" value="{pid}">'
               f'<input type="hidden" name="parent" value="{e(a)}"><input name="name" placeholder="New sub-album" maxlength="60" required>'
               '<button class="btn ghost">+ Sub-album</button></form>')
        drop = ("" if every or kids else f'<form method="post" action="/projects/albums/remove" class="album-drop"><input type="hidden" name="id" value="{pid}">'
                f'<input type="hidden" name="name" value="{e(a)}"><button class="link-btn" onclick="return confirm(\'Remove this empty album?\')">Remove album</button></form>')
        inner = (f'<ul class="gallery">{"".join(tile(p, a) for p in mine)}</ul>' if mine
                 else ("" if kids else '<p class="sub small">Nothing here yet. Tap Add and pick as many photos and videos as you like at once.</p>'))
        nest = "".join(block(k, f"{i}-{j}") for j, k in enumerate(kids))
        n_pic = sum(1 for p in every if not p["file"].lower().endswith(VIDEO_EXT))
        n_vid = len(every) - n_pic
        count = f'{n_pic} photo{"" if n_pic == 1 else "s"}' + (f' · {n_vid} video{"" if n_vid == 1 else "s"}' if n_vid else "")
        part = f'<small class="album-part">{e(parts[a])}</small>' if a in parts else (
            f'<small class="album-part">{len(kids)} sub-album{"" if len(kids) == 1 else "s"}</small>' if kids else "")
        return (f'<details class="album{" sub" if " / " in a else ""}" id="{album_id(a)}"><summary><figure>{cover}</figure>'
                f'<span class="album-name">{e(a.rsplit(" / ", 1)[-1])}{part}</span><small class="album-count">{count}</small></summary>'
                f'<div class="album-body"><div class="album-tools">{add}{sub}{drop}</div>{inner}<div class="album-kids">{nest}</div></div></details>')

    blocks = "".join(block(a, i) for i, a in enumerate(names) if " / " not in a)
    new = (f'<form method="post" action="/projects/albums" class="album-new"><input type="hidden" name="id" value="{pid}">'
           '<input name="name" placeholder="New album, e.g. Suspension" maxlength="60" required><button class="btn ghost">+ New album</button></form>')
    empty = "" if names else '<p class="sub">Make one album per job, then add its photos and videos: the parts, the mod and the work.</p>'
    tops = sum(1 for a in names if " / " not in a)
    return (f'<section class="card albums" id="albums"><div class="row-head"><h2>Work albums · {tops}</h2>{new}</div>{empty}'
            f'<div class="album-list">{blocks}</div>{ALBUM_JS}</section>')


ALBUM_JS = """<script>
(function(){
  function open(){
    var d = location.hash && document.getElementById(location.hash.slice(1));
    if (d && d.tagName === 'DETAILS') {
      for (var x = d; x; x = x.parentElement && x.parentElement.closest('details')) x.open = true;
      d.scrollIntoView({block: 'start'});
    }
  }
  document.currentScript.closest('.albums').querySelectorAll('details.album').forEach(function(d){
    d.addEventListener('toggle', function(){ try { sessionStorage.setItem('merkur-album-' + d.id, d.open ? '1' : ''); } catch (err) {} });
    try { if (sessionStorage.getItem('merkur-album-' + d.id)) d.open = true; } catch (err) {}
  });
  window.addEventListener('hashchange', open);
  open();
})();
</script>"""


def project_album_edit(conn, pid, name, remove=False, parent=""):
    """Add a new work album (or a sub-album inside one), or remove an empty one."""
    it = S.get(conn, pid)
    if not it or it["kind"] != "projects":
        return "/projects"
    data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
    names = album_names(it)
    name = re.sub(r"\s+", " ", name.replace("/", "-") if not remove else name).strip()[:60]
    if parent and not remove and name:
        name = f"{album_parent(parent)} / {name}"
    if remove:
        used = {p.get("album") for p in gallery_items(it)}
        if name not in used and not any(album_parent(a) == name and a != name for a in names):
            names = [a for a in names if a != name]
    elif name and name not in names:
        names.append(name)
    data["albums"] = names
    S.update(conn, pid, data)
    return f"/projects/{pid}#{album_id(name)}" if name and not remove else f"/projects/{pid}#albums"


def project_photos(conn, pid, action, uploads, name, stage="", album=None):
    """Add several photos at once to a stage or an album, move one to another stage or album, remove one, or make one the banner."""
    it = S.get(conn, pid)
    if not it or it["kind"] != "projects":
        return "/projects"
    data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
    pics = gallery_items(it)
    stage = stage if stage in dict(PHOTO_STAGES) else "works"
    album = album if album in album_names(it) else ""
    back = f"/projects/{pid}#{album_id(album)}" if album else f"/projects/{pid}#photos"
    if action == "photos":
        pics += [dict({"file": S.save_file(d, f), "stage": stage}, **({"album": album} if album else {})) for f, d in uploads if d]
    elif action == "album":
        for p in pics:
            if p["file"] == name:
                p.pop("album", None)
                if album:
                    p["album"] = album
    elif action == "remove":
        pics = [p for p in pics if p["file"] != name]
    elif action == "stage":
        for p in pics:
            if p["file"] == name:
                p["stage"] = stage
    elif action == "banner" and any(p["file"] == name for p in pics):
        data["photo"] = name
    data["gallery"] = pics
    S.update(conn, pid, data)
    return back if action in ("photos", "album") else f"/projects/{pid}#photos"


def banner_y(it):
    """How far down the banner photo is framed, 0 (top) to 100 (bottom); 50 is the middle."""
    try:
        return max(0, min(100, int(float(it.get("banner_pos")))))
    except (TypeError, ValueError):
        return 50


def banner_style(it):
    y = banner_y(it)
    return "" if y == 50 else f' style="object-position:50% {y}%"'


BANNER_JS = """<script>
(function(){
  var box = document.currentScript.closest('.banner'), img = box.querySelector(':scope > img'), form = box.querySelector('.banner-pos'),
      pos = form.querySelector('input[name=pos]'), start = +pos.value, y = start, drag = null;
  function set(v){ y = Math.max(0, Math.min(100, Math.round(v))); img.style.objectPosition = '50% ' + y + '%'; pos.value = y; }
  form.querySelector('[data-act=start]').onclick = function(){ box.classList.add('moving'); };
  form.querySelector('[data-act=cancel]').onclick = function(){ box.classList.remove('moving'); set(start); };
  img.addEventListener('pointerdown', function(ev){
    if (!box.classList.contains('moving')) return;
    ev.preventDefault(); img.setPointerCapture(ev.pointerId);
    var scale = img.naturalHeight / img.naturalWidth * img.clientWidth - img.clientHeight;  // how many pixels the photo can move
    drag = {y0: ev.clientY, v0: y, span: Math.max(scale, 1)};
  });
  img.addEventListener('pointermove', function(ev){ if (drag) set(drag.v0 - (ev.clientY - drag.y0) / drag.span * 100); });
  img.addEventListener('pointerup', function(){ drag = null; });
})();
</script>"""


def project_banner_pos(conn, pid, pos):
    it = S.get(conn, pid)
    if not it or it["kind"] != "projects":
        return "/projects"
    data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
    data["banner_pos"] = banner_y({"banner_pos": pos})
    S.update(conn, pid, data)
    return f"/projects/{pid}"


def project_banner(conn, pid, f, remove=False):
    it = S.get(conn, pid)
    if not it or it["kind"] != "projects":
        return "/projects"
    data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
    if remove:
        data.pop("photo", None)
    elif f and f[1]:
        data["photo"] = S.save_file(f[1], f[0])
        data.pop("banner_pos", None)  # a new photo starts in the middle
    S.update(conn, pid, data)
    return f"/projects/{pid}"


def belonging_detail(kind, it, title, photo, actions):
    if kind == "books":
        photo = photo.replace('class="hero-photo"', 'class="hero-photo cover"')
    if it.get("status") == "want":
        from .db import connect
        c = connect()
        try:
            actions = actions.replace('<div class="actions">', '<div class="actions">' + wish_button(c, kind, it, f'/{kind}/{it["id"]}'), 1)
        finally:
            c.close()
    labels = {n: l for n, l, _t, _o in S.KINDS[kind]["fields"]}
    facts = []
    for n in ("kit", "status", "author", "type", "category", "publisher", "year", "pages", "isbn", "brand", "maker", "model", "ref", "serial", "qty", "price", "weight",
              "bought_on", "condition", "location", "ip", "mac"):
        v = it.get(n)
        if v in (None, "") or n not in labels:
            continue
        v = eur(v) if n == "price" else (fmt_date(v) if n == "bought_on" else (f"{v} g" if n == "weight" else str(v)))
        facts.append(f'<li><span>{e(labels[n].split(" (")[0])}</span><b>{e(v)}</b></li>')
    tags = "".join(f'<span class="tag">{e(t)}</span>' for t in S.split_tags(it.get("tags")))
    more = "".join(f'<a href="{media_url(n)}" target="_blank"><img src="{media_url(n)}" alt=""></a>' for n in it.get("photos") or [])
    photo += f'<div class="photo-strip">{more}</div>' if more else ""
    left = (f'<section class="card">{photo}{"<div class=tags>" + tags + "</div>" if tags else ""}'
            f'<ul class="cats">{"".join(facts)}</ul></section>')
    right = f'<section class="card"><h2>Description</h2>{paragraphs(it["description"])}</section>' if it.get("description") else ""
    rows = ""
    for r in sorted(it.get("buy") or [], key=lambda r: r.get("price") if r.get("price") is not None else 1e12):
        name = e(r.get("store") or (re.sub(r"^https?://(www\.)?", "", r["url"]).split("/")[0] if r.get("url") else "Store"))
        name = f'<a href="{e(r["url"])}" rel="noreferrer" target="_blank">{name}</a>' if r.get("url") else name
        rows += f'<li><span>{name}</span><b>{eur(r["price"]) if r.get("price") is not None else ""}</b></li>'
    if rows:
        right += f'<section class="card"><h2>Where to buy</h2><ul class="cats">{rows}</ul></section>'
    back = f'<a class="btn ghost" href="{gear_url(it) if kind in S.GEAR_KINDS else "/inventory"}">Back to {e(S.KINDS[kind]["label"])}</a>'
    return page(kind, title, header(title) + actions.replace('<div class="actions">', '<div class="actions">' + back, 1)
                + cols(left, right or '<section class="card"><p class="sub">No description or places to buy yet.</p></section>'))


RECIPE_FORM_JS = """<script>
(function(){
  var form = document.currentScript.closest('form');
  var box = form.querySelector('.tag-edit'), field = box && box.querySelector('.tag-add input');
  function addTags(text){
    if (!box) return;
    var have = [].map.call(box.querySelectorAll('.chips input'), function(i){ return i.value.toLowerCase(); });
    text.split(/[,;]/).forEach(function(t){
      t = t.replace(/\\s+/g, ' ').trim().replace(/^#+/, '').trim().slice(0, 40);
      if (!t || have.indexOf(t.toLowerCase()) >= 0) return;
      have.push(t.toLowerCase());
      var chip = document.createElement('span'); chip.className = 'chip'; chip.textContent = t;
      var h = document.createElement('input'); h.type = 'hidden'; h.name = 'tag'; h.value = t;
      var x = document.createElement('button'); x.type = 'button'; x.className = 'chip-x'; x.textContent = '×';
      x.setAttribute('aria-label', 'Remove ' + t);
      chip.appendChild(h); chip.appendChild(x); box.querySelector('.chips').appendChild(chip);
    });
  }
  function takeField(){ if (field && field.value.trim()) { addTags(field.value); field.value = ''; } }
  if (field) {
    field.addEventListener('keydown', function(ev){
      if (ev.key === 'Enter' || ev.key === ',') { ev.preventDefault(); takeField(); }
    });
    field.addEventListener('input', function(){ if (/[,;]/.test(field.value)) takeField(); });
  }
  form.addEventListener('click', function(ev){
    var b = ev.target.closest('button'); if (!b) return;
    if (b.classList.contains('chip-x')) { b.parentNode.remove(); }
    else if (b.parentNode.classList.contains('tag-add')) { takeField(); field.focus(); }
    else if (b.hasAttribute('data-add-step')) {
      var list = b.parentNode.querySelector('.step-rows'), row = list.lastElementChild.cloneNode(true);
      row.querySelectorAll('textarea').forEach(function(t){ t.value = ''; });
      list.appendChild(row); row.querySelector('textarea').focus();
    } else if (b.hasAttribute('data-add-row')) {
      var ul = b.parentNode.querySelector('ul'), r = ul.lastElementChild.cloneNode(true);
      r.querySelectorAll('input').forEach(function(i){ i.value = ''; });
      ul.appendChild(r); r.querySelector('input').focus();
    } else if (b.hasAttribute('data-remove-row')) {
      var row = b.parentNode;
      if (row.parentNode.children.length > 1) row.remove(); else row.querySelectorAll('input').forEach(function(i){ i.value = ''; });
    } else if (b.hasAttribute('data-remove-step')) {
      var li = b.parentNode, rows = li.parentNode;
      if (rows.children.length > 1) li.remove(); else li.querySelectorAll('textarea').forEach(function(t){ t.value = ''; });
    }
  });
  form.addEventListener('submit', takeField);
})();
</script>"""


SCALE_JS = """<script>
function scaleIngredients(input){
  var f = (parseFloat(input.value) || 1) / (parseFloat(input.dataset.base) || 1);
  document.querySelectorAll('.ingredients li').forEach(function(li){
    var line = li.dataset.line;
    li.textContent = line.replace(/^(\\d+(?:[.,]\\d+)?)/, function(n){
      var v = parseFloat(n.replace(',', '.')) * f;
      return (Math.round(v * 100) / 100).toString().replace('.', ',');
    });
  });
}
</script>"""


def save_item(conn, kind, form, files):
    item_id = int(form["id"]) if form.get("id", "").isdigit() else None
    old = S.get(conn, item_id) if item_id else None
    fields = S.clean(kind, form)
    for k in ("source", "wish_id"):  # the link between a wish and the gear or tech item it came from
        if old and old.get(k):
            fields.setdefault(k, old[k])
    if old and kind == "projects" and form.get("part") == "basics":
        # only the basics were on the form: keep everything else that was filled in
        keep = {k: v for k, v in old.items() if k not in S.PROJECT_BASICS + ("id", "kind", "created_at", "updated_at")}
        fields = dict(keep, **fields)
    if old and kind == "projects" and old.get("gallery"):
        fields.setdefault("gallery", old["gallery"])  # photos are added on the project page, not in the form
    if old and kind == "projects" and old.get("banner_pos") is not None:
        fields.setdefault("banner_pos", old["banner_pos"])
    if old and kind == "projects" and old.get("albums"):
        fields.setdefault("albums", old["albums"])
    if old and kind == "projects" and old.get("items"):
        fields.setdefault("items", old["items"])  # the parts list rows are kept when the form is saved
    for name, _l, typ, _o in S.KINDS[kind]["fields"]:
        if typ == "photo":
            f = files.get(name)
            if f and f[1]:
                fields[name] = S.save_file(f[1], f[0])
            elif old and old.get(name):
                fields[name] = old[name]
    if kind in ("mountaineering", "camping", "snow", "gear", "wishlist"):
        from . import links
        links.apply_form(fields, form, old)
    if kind == "books":
        from . import books
        books.fill(fields, form, old)
    if kind == "groceries" and not fields.get("category"):
        fields["category"] = S.guess_grocery_category(fields.get("name", ""))
    if kind == "wishlist" and fields.get("url") and not (fields.get("price") and fields.get("photo") and fields.get("name")):
        fill_from_page(fields)
    if kind == "receipts":
        sid = old.get("spending_id") if old else None
        if form.get("add_budget") and fields.get("total"):
            d = fields.get("date") or date.today().isoformat()
            cat = fields.get("category") if fields.get("category") in B.CATEGORIES else "other"
            note = fields.get("merchant", "Receipt")
            if sid and conn.execute("SELECT 1 FROM spending WHERE id=?", (sid,)).fetchone():
                conn.execute("UPDATE spending SET date=?, amount=?, category=?, note=? WHERE id=?", (d, fields["total"], cat, note, sid))
            else:
                sid = conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                                   (d, fields["total"], cat, note)).lastrowid
            fields["spending_id"] = sid
        elif sid:
            conn.execute("DELETE FROM spending WHERE id=?", (sid,))
    if old:
        for k in ("spending_id",):
            fields.setdefault(k, None) if kind == "receipts" else None
        S.update(conn, item_id, fields)
    else:
        item_id = S.create(conn, kind, fields)
    if form.get("inbox_id", "").isdigit():
        mark_filed(conn, int(form["inbox_id"]), f"{kind}:{item_id}", learn_kind=kind)
    conn.commit()
    return item_id


def fill_from_page(fields):
    from . import ai
    try:
        info = ai.fetch_page(fields["url"])
    except Exception:
        return
    fields.setdefault("name", info["title"][:120] or None)
    if not fields.get("name"):
        fields.pop("name", None)
    if not fields.get("store") and info["site"]:
        fields["store"] = info["site"][:60]
    if fields.get("price") is None and info["price"]:
        fields["price"] = S.parse_money(info["price"])
    if not fields.get("photo") and info["image"]:
        try:
            img = info["image"] if info["image"].startswith("http") else None
            if img:
                data, mime = ai.fetch_bytes(img)
                if mime.startswith("image/"):
                    fields["photo"] = S.save_file(data, "page." + mime.split("/")[1].split("+")[0])
        except Exception:
            pass


def wishlist_bought(conn, item_id, add_budget=True):
    it = S.get(conn, item_id)
    if not it:
        return False
    data = data_of(it)
    data["status"] = "bought"
    S.update(conn, item_id, data)
    kind, _, sid = str(it.get("source") or "").partition(":")
    src = S.get(conn, int(sid)) if sid.isdigit() else None
    if src and src["kind"] == kind and kind in S.BELONGING_KINDS:  # came from a gear or tech list: it moves to Have there
        d = dict(data_of(src), status="have")
        if kind == "inventory":
            d["bought_on"] = date.today().isoformat()
        S.update(conn, src["id"], d)
    elif it.get("category") == "tech":  # the inventory is tech only
        inv = S.clean("inventory", {"name": it.get("name"), "price": it.get("price"), "bought_on": date.today().isoformat(),
                                    "type": "regular tech", "condition": "new"})
        if it.get("photo"):
            inv["photo"] = it["photo"]
        if it.get("url") or it.get("store"):
            inv["buy"] = S.clean_buy({"buy": [{"url": it.get("url"), "store": it.get("store"), "price": it.get("price")}]}, "buy")
        S.create(conn, "inventory", inv)
    if add_budget and it.get("price"):
        cat = it.get("category") if it.get("category") in B.CATEGORIES else "other"
        conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                     (date.today().isoformat(), it["price"], cat, it.get("name", "Wishlist")))
    conn.commit()
    return S.KINDS[src["kind"]]["label"] if src and src["kind"] == kind and kind in S.BELONGING_KINDS else ("Tech" if it.get("category") == "tech" else "")


# ---------- inbox ----------

def ai_prompt(conn):
    kinds = []
    for kind, meta in S.KINDS.items():
        if kind == "receipts":  # Receipts left the menu (2026-10-11); a receipt photo is filed as spending instead
            continue
        fs = []
        for n, label, typ, opts in meta["fields"]:
            if typ in ("photo", "who"):
                continue
            shown = {"buy": "list of {url, store, price}", "category": "short text", "tags": "comma list", "kit": "text"}.get(typ, typ)
            fs.append(f"{n} ({'one of ' + '/'.join(opts) if opts else shown})")
        kinds.append(f"- {kind}: {', '.join(fs)}")
    kinds.append("- spending: amount (money), category (one of " + "/".join(B.CATEGORIES) + "), note, date (YYYY-MM-DD)")
    kinds.append("- income: amount (money), source (one of " + "/".join(B.INCOME_SOURCES) + "), note")
    examples = conn.execute("SELECT summary, kind FROM ai_examples ORDER BY id DESC LIMIT 8").fetchall()
    ex = "\n".join(f'- "{r["summary"][:160]}" -> {r["kind"]}' for r in examples)
    return (f"You sort personal items into a home database. Today is {date.today().isoformat()}. Money is in euros.\n"
            "Collections and their fields:\n" + "\n".join(kinds) + "\n\n"
            "A photo of a shop receipt is spending (total as amount, shop as note, its date). A product page or a thing someone wants to buy is a wishlist item. "
            "Tech already owned (computers, phones, cameras, and network gear like routers, switches, access points, NAS) is inventory; set type to network gear for networking hardware. Dishes go to recipes, sweets and baking to desserts, drinks to cocktails. "
            "DIY, build or repair plans are projects. Food or household things to buy at the supermarket are groceries (one item per entry). Tasks and reminders like 'call the bank' are todo. A book (title, author or ISBN) is books, status have, or want for one to buy. Equipment for climbing or summiting mountains (crampons, ice axe, harness, rope, mountaineering boots) is mountaineering. Equipment just for camping (tent, sleeping bag, camp stove) is camping. Snow sports equipment (snowboard, ski, bindings, snow boots, goggles for the slopes) is snow. Every day carry (bags, backpacks, wallets, pocket knives, flashlights, watches) and gym or other sports equipment is gear (kit is the list name, usually EDC). For all four, status is have or want. Short money lines like 'spent 12 on lunch' are spending; 'got paid 1500' is income. Anything else is a note.\n"
            + ("Earlier corrections from the owner (follow these):\n" + ex + "\n" if ex else "")
            + 'Answer with JSON only: {"collection": "<name>", "confidence": <0 to 1>, "fields": {<field>: <value>}}. '
            "Use numbers for money without the euro sign. Leave out fields you cannot fill. Keep the owner's language for text.")


def describe(row):
    parts = []
    if row["text"]:
        parts.append(row["text"])
    if row["url"]:
        parts.append("Link: " + row["url"])
    if row["file_name"]:
        parts.append("File: " + row["file_name"])
    return " | ".join(parts)[:300]


def inbox_prefill(row, kind):
    guess = json.loads(row["guess"] or "{}")
    fields = dict(guess.get("fields") or {}) if guess.get("collection") == kind else {}
    if row["url"] and kind == "wishlist":
        fields.setdefault("url", row["url"])
    if row["url"] and kind in RECIPE_LIKE:
        fields.setdefault("source", row["url"])
    if row["file"] and re.search(r"\.(jpe?g|png|heic|webp|gif)$", row["file"], re.I):
        fields.setdefault("photo", row["file"])
    if row["text"] and not fields:
        target = {"notes": "body", "receipts": "note", "wishlist": "note", "projects": "description"}.get(kind, None)
        if kind in RECIPE_LIKE:
            target = "ingredients"
        if target:
            fields[target] = row["text"]
        title = S.KINDS[kind]["title"]
        fields.setdefault(title, row["text"].splitlines()[0][:80])
    return S.clean(kind, fields) | ({"photo": fields["photo"]} if fields.get("photo") else {}) if hasattr(dict, "__or__") \
        else dict(S.clean(kind, fields), **({"photo": fields["photo"]} if fields.get("photo") else {}))


def mark_filed(conn, inbox_id, target, learn_kind=None):
    row = conn.execute("SELECT * FROM inbox WHERE id=?", (inbox_id,)).fetchone()
    if not row:
        return
    conn.execute("UPDATE inbox SET status='filed', target=?, note='' WHERE id=?", (target, inbox_id))
    if learn_kind:
        guess = json.loads(row["guess"] or "{}")
        if guess.get("collection") != learn_kind:  # a correction teaches the next guesses
            conn.execute("INSERT INTO ai_examples(summary, kind) VALUES (?,?)", (describe(row), learn_kind))
    conn.commit()


def process_inbox(inbox_id):
    """Runs in the background: ask the local AI where this item belongs and file it if it is sure."""
    from . import ai
    conn = connect()
    init_all(conn)
    try:
        row = conn.execute("SELECT * FROM inbox WHERE id=?", (inbox_id,)).fetchone()
        if not row or row["status"] not in ("new",):
            return
        conn.execute("UPDATE inbox SET status='sorting' WHERE id=?", (inbox_id,))
        conn.commit()
        fname = row["file_name"].lower()
        if fname.endswith((".csv", ".xlsx", ".xlsm")):
            sid = add_sheet(conn, row["file_name"], S.MEDIA.joinpath(row["file"]).read_bytes(), row["file"])
            mark_filed(conn, inbox_id, f"sheet:{sid}")
            return
        text = row["text"]
        if row["url"]:
            try:
                info = ai.fetch_page(row["url"])
                text += f"\n\nLink: {row['url']}\nPage title: {info['title']}\nDescription: {info['description']}\n" \
                        f"Price on page: {info['price']}\nSite: {info['site']}\nPage text: {info['text'][:1500]}"
            except Exception as err:
                text += f"\n\nLink: {row['url']} (could not open it: {err})"
        image = None
        if row["file"] and re.search(r"\.(jpe?g|png|webp|gif)$", row["file"], re.I):
            mime = "image/png" if row["file"].lower().endswith("png") else "image/jpeg"
            image = (S.MEDIA.joinpath(row["file"]).read_bytes(), mime)
            text += "\n\n(See the attached photo.)"
        elif row["file"]:
            text += f"\n\nAttached file: {row['file_name']}"
        system = ai_prompt(conn)
        try:
            guess = ai.ask_json(system, text.strip() or "(empty)", image=image)
        except ai.AIUnavailable:
            raise
        except Exception:
            if not image:
                raise
            guess = ai.ask_json(system, text + "\n(The model could not look at the photo.)")
            guess["confidence"] = min(float(guess.get("confidence") or 0), 0.5)
        kind = str(guess.get("collection", "")).lower()
        conf = float(guess.get("confidence") or 0)
        conn.execute("UPDATE inbox SET guess=? WHERE id=?", (json.dumps(guess, ensure_ascii=False), inbox_id))
        conn.commit()
        if conf < 0.8 or kind not in list(S.KINDS) + ["spending", "income"]:
            conn.execute("UPDATE inbox SET status='review', note=? WHERE id=?",
                         (f"Not sure ({int(conf * 100)}%). Best guess: {kind or 'unknown'}.", inbox_id))
            conn.commit()
            return
        fields = guess.get("fields") or {}
        if kind == "spending":
            amt = S.parse_money(str(fields.get("amount", "")))
            if not amt:
                raise ValueError("no amount found")
            d = fields.get("date") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(fields.get("date", ""))) else date.today().isoformat()
            cat = fields.get("category") if fields.get("category") in B.CATEGORIES else "other"
            sid = conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                               (d, amt, cat, str(fields.get("note", ""))[:200])).lastrowid
            mark_filed(conn, inbox_id, f"spending:{sid}")
            return
        if kind == "income":
            amt = S.parse_money(str(fields.get("amount", "")))
            if not amt:
                raise ValueError("no amount found")
            src = fields.get("source") if fields.get("source") in B.INCOME_SOURCES else "other"
            iid = conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                               (B.period_key(date.today(), B.START_DAY), date.today().isoformat(), amt, src, str(fields.get("note", ""))[:200])).lastrowid
            mark_filed(conn, inbox_id, f"income:{iid}")
            return
        form = {k: ("1" if v is True else str(v)) for k, v in fields.items() if v is not None and v is not False}
        form["add_budget"] = "1" if kind == "receipts" else ""
        files = {}
        if row["file"] and image:
            form_photo = row["file"]
        else:
            form_photo = None
        if row["url"] and kind == "wishlist":
            form["url"] = row["url"]
        if row["url"] and kind in RECIPE_LIKE:
            form["source"] = row["url"]
        item_id = save_item(conn, kind, form, files)
        if form_photo and any(t == "photo" for _n, _l, t, _o in S.KINDS[kind]["fields"]):
            it = S.get(conn, item_id)
            data = {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}
            data["photo"] = form_photo
            S.update(conn, item_id, data)
        mark_filed(conn, inbox_id, f"{kind}:{item_id}")
    except Exception as err:
        conn.execute("UPDATE inbox SET status='review', note=? WHERE id=?", (str(err)[:300], inbox_id))
        conn.commit()
    finally:
        conn.close()


def start_processing(inbox_id):
    threading.Thread(target=process_inbox, args=(inbox_id,), daemon=True).start()


def undo_filed(conn, inbox_id):
    row = conn.execute("SELECT * FROM inbox WHERE id=?", (inbox_id,)).fetchone()
    if not row or not row["target"]:
        return
    kind, _, tid = row["target"].partition(":")
    if kind in S.KINDS:
        S.delete(conn, int(tid))
    elif kind in ("spending", "income"):
        conn.execute(f"DELETE FROM {kind} WHERE id=?", (int(tid),))
    elif kind == "sheet":
        delete_sheet(conn, int(tid))
    conn.execute("UPDATE inbox SET status='review', target='', note='Undone. File it yourself below.' WHERE id=?", (inbox_id,))
    conn.commit()


def target_link(target):
    kind, _, tid = target.partition(":")
    if kind in S.KINDS:
        return f'/{kind}/{tid}' if kind in DETAIL_KINDS else f'/{kind}?edit={tid}', S.KINDS[kind]["label"]
    if kind == "sheet":
        return f"/finance/{tid}", "Sheets"
    return "/budget", "Budget"


def inbox_page(conn, msg=""):
    rows = conn.execute("SELECT * FROM inbox ORDER BY id DESC LIMIT 200").fetchall()
    working = [r for r in rows if r["status"] in ("new", "sorting")]
    review = [r for r in rows if r["status"] == "review"]
    filed = [r for r in rows if r["status"] == "filed"][:15]
    kinds_opts = "".join(f'<option value="{k}">{e(m["label"])}</option>' for k, m in S.KINDS.items())
    left = """<section class="card"><form class="add" method="post" action="/inbox/add" enctype="multipart/form-data"><h2>Drop anything</h2>
<textarea class="wide" name="text" rows="5" placeholder="A note, a recipe, 'spent 12 on lunch', an idea..."></textarea>
<input class="wide" name="url" type="url" placeholder="Or paste a link">
<label class="wide">Or a photo, receipt, screenshot or spreadsheet<input type="file" name="file"></label>
<button>Send to Inbox</button>
<p class="sub small wide">The AI in LM Studio on this Mac sorts it. Nothing is sent online.</p></form></section>"""

    def what(r):
        bits = []
        if r["text"]:
            bits.append(e(r["text"][:160]))
        if r["url"]:
            bits.append(f'<a href="{e(r["url"])}" rel="noreferrer">{e(r["url"][:60])}</a>')
        if r["file"]:
            if re.search(r"\.(jpe?g|png|webp|gif)$", r["file"], re.I):
                bits.append(f'<img class="thumb" src="{media_url(r["file"])}" alt="">')
            else:
                bits.append(e(r["file_name"]))
        return "<br>".join(bits)

    right = ""
    if working:
        right += ('<meta http-equiv="refresh" content="4"><section class="card"><h2>Sorting now</h2><ul class="entries">'
                  + "".join(f'<li><div>{what(r)}<small>The local AI is reading it…</small></div></li>' for r in working)
                  + "</ul></section>")
    if review:
        items = ""
        for r in review:
            guess = json.loads(r["guess"] or "{}").get("collection", "")
            opts = kinds_opts.replace(f'value="{guess}"', f'value="{guess}" selected') if guess in S.KINDS else kinds_opts
            items += (f'<li><div>{what(r)}<small>{e(r["note"])}</small>'
                      f'<form class="inline" method="post" action="/inbox/file"><input type="hidden" name="id" value="{r["id"]}">'
                      f'<select name="kind">{opts}</select><button>File it</button></form></div>'
                      f'<div class="stack"><form method="post" action="/inbox/retry"><input type="hidden" name="id" value="{r["id"]}"><button class="x">Ask AI again</button></form>'
                      f'{del_form("/inbox/delete", r["id"], "inbox item")}</div></li>')
        right += f'<section class="card"><h2>Waiting for you · {len(review)}</h2><ul class="entries">{items}</ul></section>'
    if filed:
        items = ""
        for r in filed:
            href, label = target_link(r["target"])
            items += (f'<li><div>{what(r)}<small>Filed in <a href="{href}">{label}</a></small></div>'
                      f'<form method="post" action="/inbox/undo"><input type="hidden" name="id" value="{r["id"]}">'
                      f'<button class="x" onclick="return confirm(\'Undo? The filed record is deleted and the item waits for you here.\')">Undo</button></form></li>')
        right += f'<section class="card"><h2>Recently filed</h2><ul class="entries">{items}</ul></section>'
    if not right:
        right = '<section class="card"><p class="sub">Nothing here yet. Whatever you drop in is sorted into the right place.</p></section>'
    return page("inbox", "Inbox", header("Inbox") + flash(msg) + cols(left, right))


def inbox_add(conn, form, files):
    text, url = form.get("text", "").strip(), form.get("url", "").strip()
    f = files.get("file")
    fname, fstore = "", ""
    if f and f[1]:
        fname, fstore = f[0], S.save_file(f[1], f[0])
    if not (text or url or fstore):
        return None
    if not url:
        m = re.fullmatch(r"https?://\S+", text)
        if m:
            url, text = text, ""
    cur = conn.execute("INSERT INTO inbox(text, url, file, file_name) VALUES (?,?,?,?)", (text[:20000], url[:2000], fstore, fname[:200]))
    conn.commit()
    start_processing(cur.lastrowid)
    return cur.lastrowid


# ---------- sheets ----------

def add_sheet(conn, name, data, stored=None):
    stored = stored or S.save_file(data, name)
    rows = F.read_table(data, name)
    h = F.find_header(rows)
    key = F.layout_key(rows[h]) if rows else ""
    sid = conn.execute("INSERT INTO sheets(name, file, layout_key, header_row) VALUES (?,?,?,?)", (name[:120], stored, key, h)).lastrowid
    conn.commit()
    known = conn.execute("SELECT header_row, mapping FROM sheet_layouts WHERE layout_key=?", (key,)).fetchone()
    if known and not F.is_tracker(rows, h):
        F.store_rows(conn, sid, rows, known["header_row"], json.loads(known["mapping"]))
    return sid


def sheet_rows_raw(conn, sid):
    s = conn.execute("SELECT * FROM sheets WHERE id=?", (sid,)).fetchone()
    if not s:
        return None, []
    data = S.MEDIA.joinpath(s["file"]).read_bytes()
    return s, F.read_table(data, s["name"] if "." in s["name"] else s["file"])


def delete_sheet(conn, sid):
    conn.execute("DELETE FROM sheet_rows WHERE sheet_id=?", (sid,))
    conn.execute("DELETE FROM sheets WHERE id=?", (sid,))
    conn.commit()


def finance_page(conn, msg=""):
    sheets = conn.execute("""SELECT s.*, COUNT(r.id) AS n, COALESCE(SUM(CASE WHEN r.amount<0 THEN -r.amount END),0) AS out_,
        COALESCE(SUM(CASE WHEN r.amount>0 THEN r.amount END),0) AS in_, MIN(r.date) AS d0, MAX(r.date) AS d1
        FROM sheets s LEFT JOIN sheet_rows r ON r.sheet_id=s.id GROUP BY s.id ORDER BY s.id DESC""").fetchall()
    left = """<section class="card"><form class="add" method="post" action="/finance/upload" enctype="multipart/form-data"><h2>Add a spreadsheet</h2>
<label class="wide">Bank export or your own sheet (.csv or .xlsx)<input type="file" name="file" accept=".csv,.xlsx,.xlsm" required></label>
<button>Upload</button>
<p class="sub small wide">You match the columns once; sheets with the same layout are read automatically after that.</p></form></section>"""
    items = ""
    for s in sheets:
        tracker = json.loads(s["mapping"]).get("tracker") if s["mapping"] else None
        status = (f'Bills and debts list · {json.loads(s["mapping"]).get("added", 0)} lines added to Budget for {month_label(tracker)}' if tracker else
                  f'{s["n"]} rows · {fmt_date(s["d0"])} to {fmt_date(s["d1"])} · in {eur(s["in_"])} · out {eur(s["out_"])}'
                  if s["mapping"] else "Not read yet")
        items += (f'<li><div><a href="/finance/{s["id"]}"><b>{e(s["name"])}</b></a><small>{status}</small></div>'
                  f'{del_form("/finance/delete", s["id"], "sheet")}</li>')
    right = f'<section class="card"><h2>Sheets</h2><ul class="entries">{items}</ul></section>' if items else \
        '<section class="card"><p class="sub">No sheets yet.</p></section>'
    return page("finance", "Sheets", header("Sheets") + flash(msg) + cols(left, right))


def sheet_page(conn, sid, q, msg=""):
    s, rows = sheet_rows_raw(conn, sid)
    if not s:
        return None
    mapped = json.loads(s["mapping"]) if s["mapping"] else {}
    no_rows = not conn.execute("SELECT 1 FROM sheet_rows WHERE sheet_id=? LIMIT 1", (sid,)).fetchone()
    if not q.get("bank") and ("tracker" in mapped or (no_rows and F.is_tracker(rows, s["header_row"]))):
        return tracker_page(conn, s, rows, q, msg)
    if not s["mapping"] or q.get("remap"):
        h = int(q.get("header", [s["header_row"]])[0]) if str(q.get("header", [s["header_row"]])[0]).isdigit() else s["header_row"]
        head = rows[h] if h < len(rows) else []
        guess = mapped if mapped and "tracker" not in mapped else F.guess_mapping(head)
        ai_on = ai.available()
        if q.get("ai") and head:
            try:
                guess = F.ai_mapping(head, rows[h + 1:h + 4])
            except ai.AIUnavailable:
                msg = "The local AI is off, so the columns below are MERKUR's own guess. Check them and press Read the sheet."
            except Exception:
                msg = "The local AI answered, but not with something MERKUR could use. The columns below are MERKUR's own guess."
        col_opts = lambda role: '<option value="">not in this sheet</option>' + "".join(
            f'<option value="{i}"{" selected" if guess.get(role) == i else ""}>{e(str(c))[:40] or "column " + str(i + 1)}</option>'
            for i, c in enumerate(head))
        selects = "".join(f'<label>{label}<select name="{role}">{col_opts(role)}</select></label>' for role, label in F.ROLES)
        preview = "".join("<tr>" + "".join(f"<td>{e(str(c))[:40]}</td>" for c in r) + "</tr>" for r in rows[h:h + 6])
        left = (f'<section class="card"><form class="add" method="post" action="/finance/{sid}/map"><h2>Match the columns</h2>'
                f'<label class="wide">Header is on row <input type="number" name="header" min="1" value="{h + 1}" '
                f'onchange="location=\'/finance/{sid}?remap=1&header=\'+(this.value-1)"></label>{selects}'
                f'<button>Read the sheet</button>'
                + (f'<a class="ghost wide" href="/finance/{sid}?remap=1&header={h}&ai=1&bank=1">Let the local AI guess</a>' if ai_on else
                   '<p class="sub small wide">The local AI guess needs LM Studio running on the Mac (Developer tab, load a model, Start Server).</p>')
                + '<p class="sub small wide">Use Amount when one column has + and - values, or Money out and Money in when they are separate.</p>'
                + (f'<a class="ghost wide" href="/finance/{sid}">This is a list of bills and debts</a>' if F.is_tracker(rows, h) else "")
                + '</form></section>')
        right = f'<section class="card"><h2>{e(s["name"])}</h2><div class="scroll"><table>{preview}</table></div></section>'
        return page("finance", s["name"], header(s["name"]) + flash(msg) + cols(left, right))
    data = conn.execute("SELECT * FROM sheet_rows WHERE sheet_id=? ORDER BY date DESC, id", (sid,)).fetchall()
    trs = "".join(
        f'<tr><td>{"<span class=tag>in Budget</span>" if r["sent"] else f"<input type=checkbox name=row value={r[chr(105) + chr(100)]}>"}</td>'
        f'<td>{fmt_date(r["date"])}</td><td>{e(r["description"])}</td><td class="num {"plus" if r["amount"] > 0 else ""}">{eur(r["amount"])}</td></tr>'
        for r in data)
    left = (f'<section class="card"><h2>{e(s["name"])}</h2><p class="sub">{len(data)} rows · '
            f'in {eur(sum(r["amount"] for r in data if r["amount"] > 0))} · out {eur(-sum(r["amount"] for r in data if r["amount"] < 0))}</p>'
            f'<div class="actions"><a class="btn" href="/finance/{sid}?remap=1">Match columns again</a></div></section>'
            '<section class="card"><p class="sub small">Tick rows and send them to Budget: money out becomes spending, money in becomes income for its month.</p>'
            f'<button form="rows">Send ticked rows to Budget</button></section>')
    right = (f'<section class="card"><form id="rows" method="post" action="/finance/{sid}/send"><div class="scroll"><table>'
             f'<tr><th><input type="checkbox" onclick="document.querySelectorAll(\'input[name=row]\').forEach(c=>c.checked=this.checked)"></th>'
             f'<th>Date</th><th>Description</th><th>Amount</th></tr>{trs}</table></div></form></section>')
    return page("finance", s["name"], header(s["name"]) + flash(msg) + cols(left, right))


def month_label(key):
    try:
        return datetime.strptime(key + "-01", "%Y-%m-%d").strftime("%B %Y")
    except (TypeError, ValueError):
        return str(key)


def _same_name(a, b):
    a, b = re.sub(r"[^a-z0-9 ]", "", a.lower()).strip(), re.sub(r"[^a-z0-9 ]", "", b.lower()).strip()
    return bool(a and b) and (a in b or b in a)


def mark_existing(conn, items, month):
    """Lines that look like something already in Budget start as Leave out, with a note saying what they match."""
    bills = conn.execute("SELECT name, amount FROM bills WHERE month=?", (month,)).fetchall()
    debts = conn.execute("SELECT name, total, months, start_month FROM debts").fetchall()
    income = conn.execute("SELECT COALESCE(SUM(amount),0) FROM income WHERE month=?", (month,)).fetchone()[0]
    first, last = B.period(month, B.START_DAY)
    spent = [r["amount"] for r in conn.execute("SELECT amount FROM spending WHERE date BETWEEN ? AND ?",
                                                (first.isoformat(), last.isoformat()))]
    used = set()
    owed = [r["name"] for r in conn.execute("SELECT name FROM owed")]
    for it in items:
        dest, same = it["dest"], ""
        if dest == "income" and income:
            same = f"{month_label(month)} already has {eur(income)} of money in"
        elif dest == "bill":
            hit = next((b for b in bills if _same_name(b["name"], it["name"])), None)
            same = f'already a bill: {hit["name"]} {eur(hit["amount"])}' if hit else ""
        elif dest in ("loan", "credit"):
            # same name, or a bank loan with about the same monthly payment (a car loan you named after the car)
            bank_loan = F._has_word(it["name"].lower(), ["loan", "empréstimo", "emprestimo", "crédito", "credito", "leasing", "financ"])
            for d in debts:
                pay = B.debt_payment(d["total"], d["months"], d["start_month"], month)
                if d["name"] not in used and (_same_name(d["name"], it["name"])
                                              or (bank_loan and pay and abs(pay - it["amount"]) <= 0.03 * it["amount"])):
                    same = f'looks like {d["name"]} ({eur(pay)} a month) already in Budget'
                    used.add(d["name"])
                    break
        elif dest == "owed":
            hit = next((o for o in owed if _same_name(o, it["name"])), None)
            same = f"already under Friends and family as {hit}" if hit else ""
        elif dest.startswith("spend:") and it["amount"] in spent:
            same = f"{month_label(month)} already has a spending of {eur(it['amount'])}"
        if same:
            it["dest"], it["same"] = "skip", same


def tracker_page(conn, s, rows, q, msg=""):
    h = s["header_row"]
    month = q.get("month", [""])[0]
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        month = F.sheet_month(s["name"], rows, B.period_key(date.today(), B.START_DAY))
    items = F.tracker_rows(rows, h, month)
    mark_existing(conn, items, month)
    trs = ""
    for i, it in enumerate(items):
        opts = "".join(f'<option value="{k}"{" selected" if k == it["dest"] else ""}>{e(v)}</option>' for k, v in F.TRACKER_DEST)
        hint = " · ".join(x for x in (it.get("same", ""), it["note"]) if x)
        total_s = f'{it["total"]:.2f}' if it["total"] != "" else ""
        trs += (f'<tr><td><input name="name_{i}" value="{e(it["name"])}"><input type="hidden" name="date_{i}" value="{it["date"]}"><input type="hidden" name="before_{i}" value="{it.get("before", 0)}">'
                f'{f"<small class=sub>{e(hint)}</small>" if hint else ""}</td>'
                f'<td><input name="amount_{i}" value="{it["amount"]:.2f}" inputmode="decimal" size="7"></td>'
                f'<td><select name="dest_{i}">{opts}</select></td>'
                f'<td><input name="months_{i}" value="{it["months"]}" inputmode="numeric" size="3" placeholder="–"></td>'
                f'<td><input name="total_{i}" value="{total_s}" inputmode="decimal" size="8" placeholder="–"></td></tr>')
    done = json.loads(s["mapping"]).get("tracker") if s["mapping"] else None
    left = (f'<section class="card"><h2>Bills and debts list</h2>'
            f'<p class="sub">This sheet is a list of what you owe and pay, not a bank statement. Check where each line goes, then add them to Budget.</p>'
            + (f'<p class="sub small">Already added once to {month_label(done)}. Lines that match what is in Budget start as Leave out.</p>' if done else "")
            + f'<form class="add" method="get" action="/finance/{s["id"]}"><label class="wide">Month these are for'
            f'<input type="month" name="month" value="{month}" onchange="this.form.submit()"></label></form>'
            '<p class="sub small">Loan and Credit become monthly payments from that month until Months runs out. Months and Total come from the '
            'balance, principal and rate in your notes; change them if they are off. For Friends and family, Total is what you owe now.</p>'
            f'<button form="tracker">Add to Budget</button>'
            f'<a class="ghost wide" href="/finance/{s["id"]}?remap=1&bank=1">It is a bank statement after all</a></section>')
    right = (f'<section class="card"><form id="tracker" method="post" action="/finance/{s["id"]}/tracker">'
             f'<input type="hidden" name="month" value="{month}"><input type="hidden" name="count" value="{len(items)}">'
             f'<div class="scroll"><table class="tracker"><tr><th>Item</th><th>Amount</th><th>Goes to</th><th>Months</th><th>Total</th></tr>{trs}</table></div>'
             '</form></section>')
    return page("finance", s["name"], header(s["name"]) + flash(msg) + cols(left, right))


def tracker_import(conn, sid, form):
    """Adds the chosen lines of a bills and debts list to Budget. Returns how many were added."""
    from .db import backup
    month = form.get("month", "")
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month):
        raise ValueError("Pick the month these are for.")
    count = int(form.get("count", "0") or 0)
    backup(conn, "before-sheet-import")
    n = 0
    for i in range(count):
        dest = form.get(f"dest_{i}", "skip")
        name = (form.get(f"name_{i}") or "Bill").strip()[:80]
        if dest == "skip":
            continue
        try:
            amount = B.parse_amount(form.get(f"amount_{i}", ""))
        except ValueError:
            continue
        if dest == "bill":
            conn.execute("INSERT INTO bills(month, name, amount) VALUES (?,?,?)", (month, name, amount))
        elif dest in ("loan", "credit"):
            months = int(form.get(f"months_{i}") or 1) if str(form.get(f"months_{i}") or "1").isdigit() else 1
            try:
                total = B.parse_amount(form.get(f"total_{i}", ""))
            except ValueError:
                total = round(amount * months, 2)
            if not 1 <= months <= 600:
                continue
            before = int(form.get(f"before_{i}") or 0) if str(form.get(f"before_{i}") or "0").isdigit() else 0
            if before:  # e.g. Klarna 2nd of 3: the 1st part was paid the month before
                total, months, start = round(total + total / months * before, 2), months + before, B.add_months(month, -before)
            else:
                start = month
            conn.execute("INSERT INTO debts(name, kind, total, months, start_month) VALUES (?,?,?,?,?)",
                         (name, dest, total, months, start))
        elif dest == "owed":
            try:
                owe = B.parse_amount(form.get(f"total_{i}", ""))
            except ValueError:
                owe = amount
            conn.execute("INSERT INTO owed(name, base) VALUES (?,?)", (name, owe))
        elif dest == "income":
            src = "salary" if re.search(r"income|salary|sal[áa]rio|ordenado", name, re.I) else "other"
            conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                         (month, month + "-01", amount, src, name))
        elif dest.startswith("spend:"):
            cat = dest[6:] if dest[6:] in B.CATEGORIES else "other"
            d = form.get(f"date_{i}", "")
            d = d if d.startswith(month) else month + "-01"
            conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)", (d, amount, cat, name))
        else:
            continue
        n += 1
    conn.execute("DELETE FROM sheet_rows WHERE sheet_id=? AND sent=''", (sid,))
    conn.execute("UPDATE sheets SET mapping=? WHERE id=?", (json.dumps({"tracker": month, "added": n}), sid))
    conn.commit()
    return n


def sheet_map(conn, sid, form):
    s, rows = sheet_rows_raw(conn, sid)
    h = max(int(form.get("header", "1") or 1) - 1, 0)
    mapping = {role: int(form[role]) for role, _ in F.ROLES if form.get(role, "").isdigit()}
    if not F.mapping_ok(mapping):
        return "Pick at least the Date column and Amount (or Money out / Money in)."
    F.store_rows(conn, sid, rows, h, mapping)
    return ""


def sheet_send(conn, sid, ids):
    n = 0
    for rid in ids:
        r = conn.execute("SELECT * FROM sheet_rows WHERE id=? AND sheet_id=? AND sent=''", (rid, sid)).fetchone()
        if not r:
            continue
        if r["amount"] < 0:
            new = conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                               (r["date"], -r["amount"], "other", r["description"][:200])).lastrowid
            sent = f"spending:{new}"
        else:
            new = conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                               (r["date"][:7], r["date"], r["amount"], "other", r["description"][:200])).lastrowid
            sent = f"income:{new}"
        conn.execute("UPDATE sheet_rows SET sent=? WHERE id=?", (sent, rid))
        n += 1
    conn.commit()
    return n


# ---------- home and search ----------

def today_numbers(conn):
    today = date.today()
    key = B.period_key(today, B.START_DAY)
    first, last = B.period(key, B.START_DAY)
    income = conn.execute("SELECT COALESCE(SUM(amount),0) FROM income WHERE month=?", (key,)).fetchone()[0]
    bills = conn.execute("SELECT COALESCE(SUM(amount),0) FROM bills WHERE month=?", (key,)).fetchone()[0]
    debts = sum(B.debt_payment(r["total"], r["months"], r["start_month"], key)
                for r in conn.execute("SELECT total, months, start_month FROM debts"))
    pairs = [(r["date"], r["amount"]) for r in conn.execute("SELECT date, amount FROM spending WHERE date BETWEEN ? AND ?",
                                                                   (first.isoformat(), last.isoformat()))]
    return (B.compute_today(income, bills + debts, pairs, today, B.START_DAY) if income else None)


def home_page(conn):
    t = today_numbers(conn)
    if t:
        big = (f'<div class="big {"over" if t.over_by else ""}">{eur(t.free_now if not t.over_by else -t.over_by)}</div>'
               f'<p class="sub">{"left this month" if not t.over_by else "over budget this month"}'
               f' · {eur(t.left_today)} left today, of {eur(t.allowance)} · {t.days_left} days to go</p>')
    else:
        big = '<div class="big quiet">No income yet</div><p class="sub">Add this month\'s pay in Budget.</p>'
    hero = f'<a class="card hero link" href="/budget">{big}</a>'
    quick = """<section class="card"><form class="add" method="post" action="/inbox/add" enctype="multipart/form-data"><h2>Quick add</h2>
<textarea class="wide" name="text" rows="3" placeholder="Anything: 'spent 8 on coffee', a link, an idea..."></textarea>
<input class="wide" type="file" name="file"><button>Send to Inbox</button></form></section>"""
    waiting = conn.execute("SELECT COUNT(*) FROM inbox WHERE status='review'").fetchone()[0]
    inbox_card = (f'<a class="card link" href="/inbox"><h2>Inbox</h2><p><b>{waiting}</b> waiting for you</p></a>' if waiting else "")
    wishes = [w for w in S.list_kind(conn, "wishlist") if (w.get("status") or "wanted") in ("wanted", "waiting for sale")]
    wishes.sort(key=lambda w: -(w.get("desire") or 0))
    projects = [p for p in S.list_kind(conn, "projects") if p.get("status") == "in progress"]
    notes = [n for n in S.list_kind(conn, "notes") if n.get("pinned")]
    right = inbox_card
    if wishes:
        right += '<section class="card"><h2>Most wanted</h2><section class="grid">' + "".join(card("wishlist", w) for w in wishes[:3]) + "</section></section>"
    if projects:
        right += '<section class="card"><h2>Projects in progress</h2><section class="grid">' + "".join(card("projects", p) for p in projects[:4]) + "</section></section>"
    if notes:
        right += '<section class="card"><h2>Pinned notes</h2><section class="grid">' + "".join(card("notes", n) for n in notes[:4]) + "</section></section>"
    recent = conn.execute("SELECT * FROM inbox WHERE status='filed' ORDER BY id DESC LIMIT 5").fetchall()
    if recent:
        right += '<section class="card"><h2>Recently filed</h2><ul class="entries">' + "".join(
            f'<li><div>{e((r["text"] or r["url"] or r["file_name"])[:90])}<small>in <a href="{target_link(r["target"])[0]}">{target_link(r["target"])[1]}</a></small></div></li>'
            for r in recent) + "</ul></section>"
    if not right:
        right = '<section class="card"><p class="sub">Your most wanted things, projects in progress and pinned notes show up here.</p></section>'
    return page("home", "Home", header(date.today().strftime("%A, %d %B")) + cols(hero + quick, right))


def search_page(conn, q):
    q = q.strip()
    body = '<section class="card"><form class="search-big" action="/search"><input name="q" value="%s" placeholder="Search everything" autofocus><button>Search</button></form></section>' % e(q)
    if q:
        hits = S.search(conn, q)
        like = "%" + q + "%"
        money = conn.execute("SELECT 'spending' AS t, date, amount, note FROM spending WHERE note LIKE ? OR category LIKE ? "
                             "UNION ALL SELECT 'income', date, amount, note FROM income WHERE note LIKE ? ORDER BY date DESC LIMIT 30",
                             (like, like, like)).fetchall()
        groups = {}
        for h in hits:
            groups.setdefault(h["kind"], []).append(h)
        for kind, items in groups.items():
            body += f'<section class="card"><h2>{S.KINDS[kind]["label"]}</h2><section class="grid">' + "".join(card(kind, it) for it in items) + "</section></section>"
        if money:
            body += '<section class="card"><h2>Budget</h2><ul class="entries">' + "".join(
                f'<li><div><b class="{"plus" if r["t"] == "income" else ""}">{eur(r["amount"])}</b> {e(r["note"])}<small>{fmt_date(r["date"])}</small></div></li>'
                for r in money) + "</ul></section>"
        if not hits and not money:
            body += '<section class="card"><p class="sub">Nothing found.</p></section>'
    return page("search", "Search", header("Search") + body)


def init_all(conn):
    init(conn)


# ---------- routing ----------

def get(conn, path, q):
    init(conn)
    if path in ("/", "/home"):
        from .home import home_page as new_home
        return new_home(conn)
    if path == "/search":
        return search_page(conn, q.get("q", [""])[0])
    if path == "/inbox":
        return inbox_page(conn, q.get("msg", [""])[0])
    if path == "/agenda":
        from . import agenda
        return agenda.agenda_page(conn, q, q.get("msg", [""])[0])
    if path == "/expeditions" or path.startswith("/expeditions/"):
        from . import expeditions
        return expeditions.get(conn, path, q)
    if path == "/finance":
        return finance_page(conn, q.get("msg", [""])[0])
    m = re.fullmatch(r"/finance/(\d+)", path)
    if m:
        return sheet_page(conn, int(m.group(1)), q, q.get("msg", [""])[0])
    m = re.fullmatch(r"/([a-z]+)(?:/(\d+))?", path)
    if m and m.group(1) in S.KINDS:
        if m.group(2):
            return detail_page(conn, m.group(1), int(m.group(2)))
        return collection_page(conn, m.group(1), q, q.get("msg", [""])[0])
    return None


def post(conn, path, form, files):
    """Returns the address to go to next, or None when the path is not ours."""
    init(conn)
    if path.startswith("/agenda/"):
        from . import agenda
        return agenda.post(conn, path, form)
    if path.startswith("/expeditions/"):
        from . import expeditions
        return expeditions.post(conn, path, form, files)
    m = re.fullmatch(r"/([a-z]+)/(save|delete|bought)", path)
    if m and m.group(1) in S.KINDS:
        kind, action = m.groups()
        if action == "save":
            item_id = save_item(conn, kind, form, files)
            if form.get("inbox_id", "").isdigit():
                return "/inbox?msg=Filed."
            if kind in S.GEAR_KINDS:
                return gear_url(S.get(conn, item_id) or {"kind": kind})
            if kind in ("todo", "groceries"):
                return f"/{kind}"
            return f"/{kind}/{item_id}" if kind in DETAIL_KINDS else f"/{kind}"
        if action == "delete" and form.get("id", "").isdigit():
            S.delete(conn, int(form["id"]))
            return f"/{kind}"
        if action == "bought" and form.get("id", "").isdigit():
            where = wishlist_bought(conn, int(form["id"]), bool(form.get("add_budget")))
            return "/wishlist?msg=" + quote(f"Marked as bought and added to {where}." if where else "Marked as bought.")
    if path in ("/projects/photos", "/projects/photos/remove", "/projects/photos/banner", "/projects/photos/stage", "/projects/photos/album") and form.get("id", "").isdigit():
        return project_photos(conn, int(form["id"]), path.rsplit("/", 1)[-1], files.get("photos_list") or [], form.get("name", ""), form.get("stage", ""), form.get("album"))
    if path in ("/projects/albums", "/projects/albums/remove") and form.get("id", "").isdigit():
        return project_album_edit(conn, int(form["id"]), form.get("name", ""), remove=path.endswith("remove"), parent=form.get("parent", ""))
    if path == "/projects/banner/pos" and form.get("id", "").isdigit():
        return project_banner_pos(conn, int(form["id"]), form.get("pos", ""))
    if path in ("/projects/banner", "/projects/banner/remove") and form.get("id", "").isdigit():
        return project_banner(conn, int(form["id"]), files.get("photo"), remove=path.endswith("remove"))
    if path == "/cocktails/bar":
        from . import bar
        return bar.save(conn, form)
    if path == "/cocktails/photo":
        from . import cocktail_photos
        return cocktail_photos.pick(conn, form)
    m = re.fullmatch(r"/(todo|groceries)/(toggle|clear)", path)
    if m:
        if m.group(2) == "toggle" and form.get("id", "").isdigit():
            toggle_item(conn, m.group(1), int(form["id"]))
        elif m.group(2) == "clear":
            clear_checked(conn, m.group(1))
        return "/" if form.get("back") == "/" else f"/{m.group(1)}"
    m = re.fullmatch(r"/([a-z]+)/wish", path)
    if m and m.group(1) in S.BELONGING_KINDS and form.get("id", "").isdigit():
        wid, new = add_to_wishlist(conn, int(form["id"]))
        back = form.get("back") or "/" + m.group(1)
        back = back if back.startswith("/") and not back.startswith("//") else "/" + m.group(1)
        msg = (f"Added to {me(conn) + chr(8217) + 's' if me(conn) else 'the'} wishlist." if new else "It's already on the wishlist.") if wid else "Not found."
        return back + ("&" if "?" in back else "?") + "msg=" + quote(msg)
    m = re.fullmatch(r"/([a-z]+)/got", path)
    if m and m.group(1) in S.BELONGING_KINDS and form.get("id", "").isdigit():
        back = gear_got(conn, int(form["id"]), bool(form.get("add_budget")))
        return back + ("&" if "?" in back else "?") + "msg=" + quote("Moved to Have and counted in Budget.")
    if path == "/inbox/add":
        inbox_add(conn, form, files)
        return form.get("back") or "/inbox"
    if path in ("/inbox/undo", "/inbox/delete", "/inbox/retry", "/inbox/file") and form.get("id", "").isdigit():
        iid = int(form["id"])
        if path == "/inbox/undo":
            undo_filed(conn, iid)
        elif path == "/inbox/delete":
            conn.execute("DELETE FROM inbox WHERE id=?", (iid,))
            conn.commit()
        elif path == "/inbox/retry":
            conn.execute("UPDATE inbox SET status='new', note='' WHERE id=?", (iid,))
            conn.commit()
            start_processing(iid)
        else:
            kind = form.get("kind") if form.get("kind") in S.KINDS else "notes"
            return f"/{kind}?from_inbox={iid}"
        return "/inbox"
    if path == "/finance/upload":
        f = files.get("file")
        if not f or not f[1]:
            return "/finance?msg=Choose+a+file+first."
        try:
            sid = add_sheet(conn, f[0], f[1])
        except Exception as err:
            return "/finance?msg=" + quote(f"Could not read that file: {err}")
        return f"/finance/{sid}"
    if path == "/finance/delete" and form.get("id", "").isdigit():
        delete_sheet(conn, int(form["id"]))
        return "/finance"
    m = re.fullmatch(r"/finance/(\d+)/(map|send|tracker)", path)
    if m:
        sid = int(m.group(1))
        if m.group(2) == "tracker":
            try:
                n = tracker_import(conn, sid, form)
            except ValueError as err:
                return f"/finance/{sid}?msg=" + quote(str(err))
            return f"/budget?month={form['month']}&msg=" + quote(f"{n} lines from the sheet added to Budget.")
        if m.group(2) == "map":
            err = sheet_map(conn, sid, form)
            return f"/finance/{sid}?remap=1&bank=1&msg=" + quote(err) if err else f"/finance/{sid}?bank=1"
        n = sheet_send(conn, sid, [int(x) for x in form.get("row_list", []) if str(x).isdigit()])
        return f"/finance/{sid}?msg=" + quote(f"{n} rows sent to Budget.")
    return None
