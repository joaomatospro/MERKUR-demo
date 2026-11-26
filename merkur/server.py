"""MERKUR web app. Standard library only: nothing to install, nothing fetched online.

Run:  python3 -m merkur.server
"""
import base64
import html
import json
import re
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import budget as B
from .db import connect

STATIC = Path(__file__).resolve().parent / "static"
ASSET_V = int(max((STATIC / n).stat().st_mtime for n in ("style.css", "glass.css", "hud.css", "sidebar.css", "layout.css", "footer.css", "icon-blink.svg", "favicon.svg", "apple-touch-icon.png")))  # new stylesheet = new URL, so browsers never show an old one
# The iPhone Home Screen icon goes inside the page itself: iOS fetches a linked icon separately
# and can fail on our own https certificate, then shows a plain letter instead of the logo.
TOUCH_ICON = "data:image/png;base64," + base64.b64encode((STATIC / "apple-touch-icon.png").read_bytes()).decode()
PORT = int(os.environ.get("MERKUR_PORT", "8765"))
BOOT = str(time.time_ns())  # changes on every start, so open pages can tell the server restarted
RELOAD = os.environ.get("MERKUR_RELOAD") == "1"  # set by merkur.reloader (start.command)

NAV_GROUPS = [
    ("", [("home", "Home", "/"), ("inbox", "Inbox", "/inbox"), ("agenda", "Agenda", "/agenda")]),
    ("Lists", [("todo", "To Do", "/todo"), ("wishlist", "Wishlist", "/wishlist"), ("groceries", "Groceries", "/groceries")]),
    ("Finance", [("budget", "Budget", "/budget"), ("finance", "Sheets", "/finance")]),
    ("Library", [("books", "Books", "/books"), ("inventory", "Tech", "/inventory")]),
    ("Adventure", [("expeditions", "Expeditions", "/expeditions"), ("mountaineering", "Mountaineering", "/mountaineering"), ("camping", "Camping", "/camping"), ("snow", "Snow", "/snow"), ("gear", "EDC", "/gear")]),
    ("Food &amp; Drinks", [("recipes", "Recipes", "/recipes"), ("desserts", "Desserts", "/desserts"), ("cocktails", "Cocktails", "/cocktails")]),
    ("Workshop", [("projects", "Projects", "/projects"), ("notes", "Notes", "/notes")]),
    ("", [("search", "Search", "/search"), ("account", "Account", "/account")]),
]
NAV = [link for _g, links in NAV_GROUPS for link in links]

e = html.escape


def eur(x):
    s = f"{abs(x):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return ("-" if x < 0 else "") + s + " €"


def page(active, title, body):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="MERKUR">
<meta name="theme-color" content="#141416">
<link rel="icon" href="/static/favicon.svg?v={ASSET_V}" type="image/svg+xml">
<link rel="apple-touch-icon" sizes="180x180" href="{TOUCH_ICON}">
<link rel="stylesheet" href="/static/style.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/glass.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/hud.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/sidebar.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/layout.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/footer.css?v={ASSET_V}">
<title>{e(title)} · MERKUR</title></head>
<body><script>try{{if(localStorage.getItem('sbMini')==='1')document.body.classList.add('sb-mini');var z=localStorage.getItem('uiSize');if(z)document.documentElement.dataset.size=z}}catch(e){{}}document.body.classList.toggle('sb-auto',innerWidth>720&&innerWidth<1100&&innerHeight>500)</script>
{HUD}<div class="sb-scrim" onclick="document.body.classList.remove('menu-open')"></div>{sidebar(active)}
<header class="topbar"><a class="brand" href="/"><img src="/static/icon-blink.svg?v={ASSET_V}" alt=""> MERKUR</a>
<button type="button" class="burger" aria-label="Menu" onclick="document.body.classList.toggle('menu-open')"><span></span></button></header>
<main>{body}</main>{FOOTER}{dock(active)}{SIDE_JS}{RELOAD_JS if RELOAD else ''}</body></html>"""



# Schematic frame behind every page: thin lines, + marks at the corners, a faint reticle, small labels (static/hud.css).
HUD = ('<div class="hud" aria-hidden="true"><i class="ht"></i><i class="hb"></i><i class="vl"></i><i class="vr"></i>'
       '<b class="c1"></b><b class="c2"></b><b class="c3"></b><b class="c4"></b><div class="ret"></div>'
       '<span class="lb">54.03° N · 6.55° E</span><span class="lt">MERKUR · SYS 01</span></div>')

ICON = {
    "home": '<path d="M4 11l8-7 8 7v9H4z"/><path d="M10 20v-5h4v5"/>',
    "agenda": '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "todo": '<path d="M4 6.5l1.8 1.8L9 5M4 12.5l1.8 1.8L9 11M4 18.5l1.8 1.8L9 17M12.5 7h7.5M12.5 13h7.5M12.5 19h7.5"/>',
    "budget": '<path d="M17 6.5A6.5 6.5 0 1 0 17 17.5M4 10h9M4 14h9"/>',
    "more": '<path d="M4 7h16M4 12h16M4 17h16"/>',
}

ICON.update({
    "inbox": '<path d="M3 13l2.5-8h13L21 13v6H3zM3 13h5l1.5 2.5h5L16 13h5"/>',
    "wishlist": '<path d="M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0 1 12 7.6 4.3 4.3 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z"/>',
    "groceries": '<path d="M3 4h2.2l2.3 11h10.8l2-8H6.4"/><circle cx="9.5" cy="19.5" r="1.4"/><circle cx="17" cy="19.5" r="1.4"/>',
    "finance": '<rect x="4" y="3.5" width="16" height="17" rx="2"/><path d="M4 9h16M4 14.5h16M10 9v11.5"/>',
    "books": '<path d="M4 5.5C6.5 4.5 9.5 4.5 12 6c2.5-1.5 5.5-1.5 8-.5V19c-2.5-1-5.5-1-8 .5-2.5-1.5-5.5-1.5-8-.5zM12 6v13.5"/>',
    "inventory": '<rect x="3" y="5" width="18" height="11" rx="1.5"/><path d="M8 20h8M12 16v4"/>',
    "expeditions": '<path d="M3 19l6-11 4 6 2-3 6 8z"/><path d="M9 8l1.5 2.5"/>',
    "mountaineering": '<path d="M6 21l5-16M11 5l3 3M11 5l-3 2M14 21l-3-7"/>',
    "camping": '<path d="M3 20L12 5l9 15zM12 5v15M9 20l3-5 3 5"/>',
    "snow": '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5 12 6l2.5-1.5M9.5 19.5 12 18l2.5 1.5"/>',
    "gear": '<rect x="4" y="7" width="16" height="12" rx="2"/><path d="M9 7V5h6v2M4 12h16"/>',
    "recipes": '<path d="M6 3v8a2 2 0 0 0 4 0V3M8 11v10M16 21V3c-2 1.5-3 4-3 7h3"/>',
    "desserts": '<path d="M5 12h14l-1.5 8h-11zM7 12a5 5 0 0 1 10 0M12 4v3"/>',
    "cocktails": '<path d="M5 4h14l-7 8zM12 12v7M8 20h8"/>',
    "projects": '<path d="M14.5 6.5a4 4 0 0 0 5 5L12 19a2.1 2.1 0 0 1-3-3l7.5-7.5zM14.5 6.5l3-3"/>',
    "notes": '<path d="M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h5"/>',
    "account": '<circle cx="12" cy="8.5" r="3.5"/><path d="M5 20c1-4 4-5.5 7-5.5s6 1.5 7 5.5"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.3-4.3"/>',
    "out": '<path d="M14 4h5v16h-5M10 8l-4 4 4 4M6 12h10"/>',
    "chev": '<path d="M15 6l-6 6 6 6"/>',
})


def side_info():
    """(open to-dos, groceries to buy, who is logged in, their role) for the sidebar; quiet if anything fails."""
    try:
        from . import auth
        from . import store as S
        conn = connect()
        try:
            todo = sum(1 for t in S.list_kind(conn, "todo") if not t.get("done"))
            gro = sum(1 for g in S.list_kind(conn, "groceries") if not g.get("bought"))
            uid = getattr(auth.CURRENT, "user_id", None)
            u = conn.execute("SELECT u.username, u.role, p.full_name FROM users u LEFT JOIN profile p ON p.user_id=u.id WHERE u.id=?", (uid,)).fetchone()
        finally:
            conn.close()
        name = ((u["full_name"] or "").split() or [u["username"]])[0] if u else ""
        return todo, gro, name, (u["role"] if u else "")
    except Exception:
        return 0, 0, "", ""


def sidebar(active):
    todo, gro, name, role = side_info()
    badges = {"todo": (todo, "red"), "groceries": (gro, "")}

    def item(key, label, url):
        n, cls = badges.get(key, (0, ""))
        badge = f'<b class="sb-badge {cls}">{n}</b>' + ('<i class="sb-dot"></i>' if cls else "") if n else ""
        return (f'<a class="sb-i{" on" if key == active else ""}" href="{url}" title="{label}">'
                f'{svg(key) if key in ICON else ""}<span>{label}</span>{badge}</a>')

    groups = "".join((f'<div class="sb-grp">{group}</div>' if group else "")
                     + "".join(item(*it) for it in items if it[0] not in ("search", "account"))
                     for group, items in NAV_GROUPS)
    user = (f'<div class="sb-user"><span class="sb-ava">{e(name[:1].upper() or "M")}</span>'
            f'<span class="sb-who"><b>{e(name)}</b><small>{e(role.title())}</small></span>'
            f'<form method="post" action="/logout"><button class="sb-out" title="Log out" aria-label="Log out">{svg("out")}</button></form></div>')
    return (f'<aside class="side"><a class="sb-brand" href="/"><img src="/static/icon-blink.svg?v={ASSET_V}" alt=""><span>MERKUR</span></a>'
            f'<button class="sb-tog" type="button" aria-label="Collapse the menu">{svg("chev")}</button>'
            f'<form class="sb-search" action="/search">{svg("search")}<input name="q" placeholder="Search..." autocomplete="off"><kbd>⌘K</kbd></form>'
            f'<div class="sb-scroll">{groups}</div>'
            f'<div class="sb-bottom">{item("account", "Account", "/account")}{user}</div></aside>')


# Collapse button (remembered on this device), ⌘K / Ctrl+K to search, Escape closes the phone drawer.
SIDE_JS = """<script>
(function(){
  var b = document.body, t = document.querySelector('.sb-tog'), q = document.querySelector('.sb-search input');
  if (t) t.addEventListener('click', function(){
    var mini = b.classList.toggle('sb-mini');
    try { localStorage.setItem('sbMini', mini ? '1' : '0'); } catch (e) {}
  });
  // narrow windows fold the sidebar to icons by themselves; wide again = back to how you left it
  function fit(){ b.classList.toggle('sb-auto', innerWidth > 720 && innerWidth < 1100 && innerHeight > 500); }
  var ft; window.addEventListener('resize', function(){ clearTimeout(ft); ft = setTimeout(fit, 80); });
  document.addEventListener('keydown', function(ev){
    if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k' && q) { ev.preventDefault(); b.classList.remove('sb-mini'); q.focus(); }
    if (ev.key === 'Escape') b.classList.remove('menu-open');
  });
})();
</script>"""


def svg(name):
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{ICON[name]}</svg>'


def dock(active):
    """Floating glass bar at the bottom of the phone screen; More opens the full menu."""
    links = "".join(f'<a href="{url}" class="{"on" if key == active else ""}">{svg(key)}<span>{label}</span></a>'
                    for key, label, url in (("home", "Home", "/"), ("agenda", "Agenda", "/agenda"), ("todo", "To Do", "/todo"), ("budget", "Budget", "/budget")))
    more = ('<button type="button" onclick="document.body.classList.toggle(\'menu-open\')">'
            f'{svg("more")}<span>More</span></button>')
    return f'<nav class="dock" aria-label="Quick menu">{links}{more}</nav>'


VERSION = "1.1"
# About strip at the bottom of every page (static/footer.css). The turbine's blades turn slowly; the Merkur wind farm is the name's origin.
FOOTER = ('<footer class="fb" aria-label="About MERKUR">'
          f'<img src="/static/icon-blink.svg?v={ASSET_V}" alt=""><div class="fb-name"><b>MERKUR</b><span>Personal home infrastructure</span></div><i class="fb-sep"></i>'
          '<svg class="fb-turb" viewBox="0 0 26 34" aria-hidden="true"><path d="M10.8 32L12.1 13h1.8L15.2 32z"/><path d="M4 32h18"/><g class="blades"><circle cx="13" cy="10" r="2.2"/><path transform="rotate(0 13 10)" d="M13 7.8C15.4 6.4 14.2 2.8 13 2C12.2 4.4 11.8 6.8 13 7.8z"/><path transform="rotate(120 13 10)" d="M13 7.8C15.4 6.4 14.2 2.8 13 2C12.2 4.4 11.8 6.8 13 7.8z"/><path transform="rotate(240 13 10)" d="M13 7.8C15.4 6.4 14.2 2.8 13 2C12.2 4.4 11.8 6.8 13 7.8z"/></g></svg>'
          '<div class="fb-orig">Named after the Merkur offshore wind farm<br><span class="fb-mono fb-coord">54.03° N · 6.55° E</span></div><i class="fb-sep"></i>'
          '<span class="fb-mono">© 2026 · João Matos</span>'
          f'<div class="fb-right"><span class="fb-pill fb-mono"><i class="fb-dot"></i>Online · local only</span><span class="fb-pill fb-mono">v{VERSION}</span></div></footer>')

# After a code change the server restarts; this refreshes the open page once it is back.
# It waits while you are typing in a form, so nothing you entered is lost.
RELOAD_JS = """<script>
(function(){
  var boot = null, typed = false;
  document.addEventListener('input', function(){ typed = true; }, true);
  function check(){
    if (document.hidden) return;
    fetch('/__boot', {cache: 'no-store'}).then(function(r){ return r.text(); }).then(function(t){
      if (boot === null) boot = t;
      else if (t !== boot && !typed) location.replace(location.href);
    }).catch(function(){});
  }
  check();
  setInterval(check, 1500);
})();
</script>"""




# ---------- budget page ----------

def start_month(conn, key):
    """The first time a month is opened, last month's bills are copied into it."""
    if conn.execute("SELECT 1 FROM months_started WHERE month=?", (key,)).fetchone():
        return
    prev = conn.execute("SELECT MAX(month) AS m FROM bills WHERE month<?", (key,)).fetchone()["m"]
    if prev:
        conn.execute("INSERT INTO bills(month, name, amount) SELECT ?, name, amount FROM bills WHERE month=?", (key, prev))
    conn.execute("INSERT INTO months_started VALUES (?)", (key,))
    conn.commit()


def chart_svg(series, days_total, first):
    """Bars = spent per day, line = that morning's allowance."""
    if not series:
        return ""
    W, H, pad_l, pad_b, pad_t = 640, 180, 44, 22, 10
    peak = max([a for _, a, _ in series] + [s for _, _, s in series] + [1])
    step = (W - pad_l - 8) / days_total
    y = lambda v: pad_t + (H - pad_t - pad_b) * (1 - v / peak)
    parts = []
    for i, (d, allow, spent) in enumerate(series):
        x = pad_l + i * step
        over = spent > allow
        if spent:
            parts.append(f'<rect class="sbar{" over" if over else ""}" x="{x + step * .15:.1f}" y="{y(spent):.1f}" '
                         f'width="{step * .7:.1f}" height="{y(0) - y(spent):.1f}"><title>{d.day}: spent {eur(spent)}, allowance {eur(allow)}</title></rect>')
    pts = " ".join(f"{pad_l + (i + .5) * step:.1f},{y(a):.1f}" for i, (_, a, _) in enumerate(series))
    parts.append(f'<polyline class="allow" points="{pts}"/>')
    ticks = []
    for v in (0, peak / 2, peak):
        ticks.append(f'<line class="grid" x1="{pad_l}" x2="{W - 8}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                     f'<text x="{pad_l - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:.0f}</text>')
    for day in (1, 8, 15, 22, days_total):
        label = (first + timedelta(days=day - 1)).day
        ticks.append(f'<text x="{pad_l + (day - .5) * step:.1f}" y="{H - 6}" text-anchor="middle">{label}</text>')
    return (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Daily spending against allowance">'
            + "".join(ticks) + "".join(parts) + "</svg>")


def debts_overview(debt_rows, owed_rows, key):
    """What you owe in total and when each loan or credit ends, from the budget month `key` on."""
    rows = []
    for r in debt_rows:
        n, left_after = B.debt_status(r["total"], r["months"], r["start_month"], key)
        upcoming = B.months_between(r["start_month"], key) < 0
        if not n and not upcoming:
            continue
        pay = B.debt_payment(r["total"], r["months"], r["start_month"], key)
        owe = round(left_after + pay, 2) if n else r["total"]
        end = B.add_months(r["start_month"], r["months"] - 1)
        rows.append({"name": r["name"], "kind": r["kind"], "owe": owe, "start": r["start_month"], "end": end,
                     "monthly": round(r["total"] / r["months"], 2)})
    family = round(sum(o["owed"] for o in owed_rows), 2)
    if not rows and not family:
        return ""
    rows.sort(key=lambda x: x["end"])
    span = max([B.months_between(key, x["end"]) + 1 for x in rows] + [6])
    label = lambda k: datetime.strptime(k + "-01", "%Y-%m-%d").strftime("%b %Y")

    # monthly loan and credit payments from now on: shows the steps down as debts end
    W, H, pad_l, pad_b, pad_t = 640, 150, 44, 22, 10
    totals = [round(sum(B.debt_payment(r["total"], r["months"], r["start_month"], B.add_months(key, i)) for r in debt_rows), 2)
              for i in range(span)]
    peak = max(totals + [1])
    step = (W - pad_l - 8) / span
    y = lambda v: pad_t + (H - pad_t - pad_b) * (1 - v / peak)
    pts = []
    for i, v in enumerate(totals):
        pts += [f"{pad_l + i * step:.1f},{y(v):.1f}", f"{pad_l + (i + 1) * step:.1f},{y(v):.1f}"]
    area = f'<polygon class="due" points="{pad_l},{y(0):.1f} {" ".join(pts)} {pad_l + span * step:.1f},{y(0):.1f}"/>'
    ticks = "".join(f'<line class="grid" x1="{pad_l}" x2="{W - 8}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                    f'<text x="{pad_l - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:.0f}</text>' for v in (0, peak / 2, peak))
    every = max(1, round(span / 6))
    ticks += "".join(f'<text x="{pad_l + (i + .5) * step:.1f}" y="{H - 6}" text-anchor="middle">'
                     f'{datetime.strptime(B.add_months(key, i) + "-01", "%Y-%m-%d").strftime("%b %y")}</text>'
                     for i in range(0, span, every))
    drops = "".join(f'<title>{label(B.add_months(key, i))}: {eur(v)}</title>' for i, v in enumerate(totals[:1]))
    svg = (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Loan and credit payments per month from now on">'
           f'{ticks}{area}{drops}</svg>')

    # one bar per debt on the same months
    bars = ""
    for x in rows:
        a = max(B.months_between(key, x["start"]), 0)
        b = B.months_between(key, x["end"]) + 1
        bars += (f'<li><div class="dl-head"><b>{e(x["name"])}</b> <span class="tag">{B.DEBT_KINDS.get(x["kind"], x["kind"])}</span>'
                 f'<span class="dl-owe">{eur(x["owe"])}</span></div>'
                 f'<div class="dl-track"><span style="left:{a / span * 100:.2f}%;width:{(b - a) / span * 100:.2f}%"></span></div>'
                 f'<small>{eur(x["monthly"])} a month · last payment {label(x["end"])}</small></li>')
    total = round(sum(x["owe"] for x in rows), 2)
    next_end = next((x for x in rows if x["end"] >= key), None)
    after = ""
    if next_end:
        later = B.add_months(next_end["end"], 1)
        freed = round(totals[0] - sum(B.debt_payment(r["total"], r["months"], r["start_month"], later) for r in debt_rows), 2)
        after = (f'<p class="sub small">Next to finish: {e(next_end["name"])} in {label(next_end["end"])}. '
                 f'From {label(later)} you pay {eur(totals[0] - freed if freed > 0 else totals[0])} a month'
                 f'{" (" + eur(freed) + " less)" if freed > 0 else ""}.</p>')
    return f"""<section class="card debts-view"><h2>What I owe</h2>
<dl class="stats"><div><dt>Loans and credit</dt><dd>{eur(total)}</dd></div>
<div><dt>Friends and family</dt><dd>{eur(family)}</dd></div>
<div><dt>In total</dt><dd>{eur(total + family)}</dd></div>
<div><dt>Paying a month now</dt><dd>{eur(totals[0])}</dd></div></dl>
{after}<h3 class="sub small">Payments per month from {label(key)}</h3>{svg}
<ul class="debt-lines">{bars}</ul></section>"""


def delete_button(kind, row_id, key, what):
    return (f'<form method="post" action="/budget/delete"><input type="hidden" name="kind" value="{kind}">'
            f'<input type="hidden" name="id" value="{row_id}"><input type="hidden" name="month" value="{key}">'
            f'<button class="x" title="Delete" aria-label="Delete" onclick="return confirm(\'Delete this {what}?\')">Delete</button></form>')


def owed_list(conn):
    """Friends and family loans with what is owed now and what was paid back."""
    out = []
    for r in conn.execute("""SELECT o.id, o.name, o.base, COALESCE(SUM(s.amount), 0) AS paid FROM owed o
            LEFT JOIN owed_payments p ON p.owed_id=o.id LEFT JOIN spending s ON s.id=p.spending_id
            GROUP BY o.id ORDER BY o.id"""):
        out.append(dict(r, owed=round(r["base"] - r["paid"], 2)))
    return out


def budget_page(conn, query, msg=""):
    today = date.today()
    key = query.get("month", [B.period_key(today, B.START_DAY)])[0]
    try:
        named = datetime.strptime(key + "-01", "%Y-%m-%d").date()  # the month the budget is named after
    except ValueError:
        key = B.period_key(today, B.START_DAY)
        named = datetime.strptime(key + "-01", "%Y-%m-%d").date()
    first, last = B.period(key, B.START_DAY)  # with payday on the 28th: 28th of last month to the 27th
    current = key == B.period_key(today, B.START_DAY)
    start_month(conn, key)

    spend_rows = conn.execute(
        "SELECT id, date, amount, category, note FROM spending WHERE date BETWEEN ? AND ? ORDER BY date DESC, id DESC",
        (first.isoformat(), last.isoformat()),
    ).fetchall()
    income_rows = conn.execute(
        "SELECT id, date, amount, source, note FROM income WHERE month=? ORDER BY date DESC, id DESC", (key,)
    ).fetchall()
    bill_rows = conn.execute("SELECT id, name, amount FROM bills WHERE month=? ORDER BY amount DESC", (key,)).fetchall()
    pairs = [(r["date"], r["amount"]) for r in spend_rows]
    income = round(sum(r["amount"] for r in income_rows), 2)
    bills = round(sum(r["amount"] for r in bill_rows), 2)
    debt_rows = conn.execute("SELECT id, name, kind, total, months, start_month, paid_before FROM debts ORDER BY start_month, id").fetchall()
    debts_now = [(r, B.debt_payment(r["total"], r["months"], r["start_month"], key)) for r in debt_rows]
    debt_month = round(sum(p for _, p in debts_now), 2)
    fixed = round(bills + debt_month, 2)  # bills plus this month's loan and credit payments

    prev_m = (named - timedelta(days=1)).strftime("%Y-%m")
    next_m = (named.replace(day=28) + timedelta(days=4)).strftime("%Y-%m")
    span = f'{first.day} {first:%b} – {last.day} {last:%b}'
    head = (f'<header class="top"><h1>Budget</h1><div class="months">'
            f'<a href="/budget?month={prev_m}">‹</a><span>{named.strftime("%B %Y")} <small>{span}</small></span>'
            f'<a href="/budget?month={next_m}">›</a></div></header>')
    flash = f'<p class="flash">{e(msg)}</p>' if msg else ""
    day_default = today.isoformat() if current else first.isoformat()

    # --- top number
    summary = B.month_summary(income, fixed, pairs)
    if not income_rows:
        hero = (f'<section class="card hero"><div class="big quiet">No income yet</div>'
                f'<p class="sub">Add your pay for {named.strftime("%B")} ({span}) below. Your daily allowance starts from it.</p></section>')
        until = None
    elif current:
        t = B.compute_today(income, fixed, pairs, today, B.START_DAY)
        if t.over_by > 0:
            big = f'<div class="big over">Over by {eur(t.over_by)}</div><p class="sub">Allowance is 0 € until more income comes in.</p>'
        else:
            big = (f'<div class="big">{eur(t.free_now)}</div>'
                   f'<p class="sub">left this month after bills and loans</p>')
        hero = f"""<section class="card hero">{big}
<dl class="stats"><div><dt>Left today</dt><dd class="{"over" if t.left_today < 0 else ""}">{eur(t.left_today)} <small>of {eur(t.allowance)}</small></dd></div>
<div><dt>Days left</dt><dd>{t.days_left}</dd></div>
<div><dt>Spent this month</dt><dd>{eur(t.spent_before + t.spent_today)}</dd></div>
<div><dt>Free after bills and loans</dt><dd>{eur(t.flexible)}</dd></div></dl></section>"""
        until = today
    else:
        past = first < today
        val = summary["saved"] if past else income - fixed
        hero = f"""<section class="card hero"><div class="big {'over' if val < 0 else ''}">{eur(val)}</div>
<p class="sub">{"Saved" if past else "Free after bills"} · spent {eur(summary['spent'])} of {eur(income - fixed)}</p></section>"""
        until = last if past else None

    # --- add forms
    cats = "".join(f'<option>{c}</option>' for c in B.CATEGORIES)
    sources = "".join(f'<option value="{k}">{v}</option>' for k, v in B.INCOME_SOURCES.items())
    spend_form = f"""<form class="add" method="post" action="/budget/spend">
<input type="hidden" name="month" value="{key}">
<input name="amount" inputmode="decimal" placeholder="Amount €" required>
<select name="category">{cats}</select>
<input class="wide" name="note" placeholder="Note (optional)">
<input name="date" type="date" value="{day_default}">
<select name="pay" onchange="var v=this.value;this.form.querySelectorAll('.parts').forEach(function(x){{x.hidden=v==='0'}})"><option value="0">Paid now</option><option value="3">Pay in 3 (e.g. Klarna)</option><option value="4">Pay in 4</option><option value="6">Credit, 6 months</option><option value="12">Credit, 12 months</option><option value="24">Credit, 24 months</option></select>
<select class="parts" name="amount_is" hidden><option value="part">Amount is one part</option><option value="full">Amount is the full price</option></select>
<label class="parts sub small" hidden>Parts paid before this month<input name="paid_parts" type="number" min="0" max="23" value="0" inputmode="numeric"></label>
<button>Add spending</button>
<p class="parts sub small wide" hidden>One part a month is counted from the month of the date above until it is paid off. A part paid this month is not "before": leave it at 0 if this is the first.</p></form>"""
    income_form = f"""<form class="add" method="post" action="/budget/income">
<input type="hidden" name="month" value="{key}">
<input name="amount" inputmode="decimal" placeholder="Amount €" required>
<select name="source">{sources}</select>
<input class="wide" name="note" placeholder="What was it? (optional)">
<input class="wide" name="date" type="date" value="{day_default}">
<button class="wide">Add income</button></form>"""

    # --- chart
    series = B.daily_series(income, fixed, pairs, key, until, B.START_DAY) if until else []
    chart = (f'<section class="card"><h2>Daily spend vs allowance</h2>{chart_svg(series, (last - first).days + 1, first)}'
             '<p class="legend"><span class="k bar"></span> spent <span class="k over"></span> over that day\'s allowance '
             '<span class="k line"></span> allowance</p></section>') if series else ""

    # --- money in and bills
    inc_html = "".join(
        f"""<li><div><b class="plus">+{eur(r['amount'])}</b> <span class="tag">{e(B.INCOME_SOURCES.get(r['source'], r['source']))}</span>
<small>{datetime.strptime(r['date'], '%Y-%m-%d').strftime('%a %d %b')}{' · ' + e(r['note']) if r['note'] else ''}</small></div>
{delete_button('income', r['id'], key, 'income')}</li>""" for r in income_rows)
    by_src = {}
    for r in income_rows:
        by_src[r["source"]] = by_src.get(r["source"], 0) + r["amount"]
    src_line = " · ".join(f"{e(B.INCOME_SOURCES.get(s, s))} {eur(v)}" for s, v in by_src.items())
    income_card = (f'<section class="card"><h2>Money in · {eur(income)}</h2>'
                   f'{f"<p class=sub>{src_line}</p>" if len(by_src) > 1 else ""}'
                   f'<ul class="entries">{inc_html}</ul></section>') if income_rows else ""

    bill_html = "".join(
        f"""<li><div><b>{eur(r['amount'])}</b> <span>{e(r['name'])}</span></div>{delete_button('bill', r['id'], key, 'bill')}</li>"""
        for r in bill_rows)
    bills_card = f"""<section class="card"><h2>Monthly bills · {eur(bills)}</h2>
<p class="sub small">Rent, subscriptions and other fixed costs. They are copied into each new month.</p>
<ul class="entries">{bill_html}</ul></section>"""
    bill_form = f"""<form class="add" method="post" action="/budget/bill">
<input type="hidden" name="month" value="{key}">
<input name="name" placeholder="Bill, e.g. Rent" required><input class="wide" name="amount" inputmode="decimal" placeholder="Amount €" required>
<button>Add bill</button><p class="sub small wide">Copied into every new month.</p></form>"""

    # --- loans and credit
    debt_items = []
    for r, pay in debts_now:
        n, left = B.debt_status(r["total"], r["months"], r["start_month"], key)
        upcoming = B.months_between(r["start_month"], key) < 0
        if not n and not (upcoming and current):
            continue  # paid off before this month, or not started yet (only today's month lists what is coming)
        start = datetime.strptime(r["start_month"] + "-01", "%Y-%m-%d").strftime("%b %Y")
        before = r["paid_before"]
        detail = (f"payment {n + before} of {r['months'] + before} · {eur(left)} left after this one" if n
                  else f"first payment {start} · {r['months']} payments" + (f" ({before} paid before)" if before else ""))
        debt_items.append(f"""<li><div><b>{eur(pay)}</b> <span>{e(r['name'])}</span> <span class="tag">{B.DEBT_KINDS.get(r['kind'], r['kind'])}</span>
<small>{detail} · total {eur(r['total'])}</small></div>{delete_button('debt', r['id'], key, 'loan or credit')}</li>""")
    debts_card = f"""<section class="card"><h2>Loans and credit · {eur(debt_month)} this month</h2>
<p class="sub small">Each monthly payment is taken off like a bill until it is paid off.</p>
<ul class="entries">{"".join(debt_items)}</ul></section>"""
    # --- friends and family: no end date, pay back when you can
    owed_rows = owed_list(conn)
    owed_items = "".join(f"""<li><div><b>{eur(r['owed'])}</b> <span>{e(r['name'])}</span>
<small>{"paid back " + eur(r['paid']) + " so far" if r['paid'] else "nothing paid back yet"}</small>
<form class="inline" method="post" action="/budget/owed/pay"><input type="hidden" name="id" value="{r['id']}"><input type="hidden" name="month" value="{key}">
<input name="amount" inputmode="decimal" placeholder="Paid back €" required><input type="hidden" name="date" value="{day_default}"><button>Paid</button></form>
<form class="inline" method="post" action="/budget/owed/set"><input type="hidden" name="id" value="{r['id']}"><input type="hidden" name="month" value="{key}">
<input name="amount" inputmode="decimal" placeholder="I owe now €" required><button class="ghost">Set</button></form></div>
{delete_button('owed', r['id'], key, 'friends and family loan')}</li>""" for r in owed_rows)
    owed_total = round(sum(r["owed"] for r in owed_rows), 2)
    owed_card = f"""<section class="card"><h2>Friends and family · {eur(owed_total)} owed</h2>
<p class="sub small">No end date and no fixed payment. What you pay back counts as spending that month; deleting that spending undoes the payment.</p>
<ul class="entries">{owed_items}</ul></section>""" if owed_rows else ""
    owed_form = f"""<form class="add" method="post" action="/budget/owed">
<input type="hidden" name="month" value="{key}">
<input class="wide" name="name" placeholder="Who, e.g. Parents" required>
<input class="wide" name="amount" inputmode="decimal" placeholder="I owe €" required>
<button class="wide">Add</button>
<p class="sub small wide">For money from a friend or family: pay back when you can, and change what you owe at any time.</p></form>"""
    debt_form = f"""<form class="add" method="post" action="/budget/debt">
<input type="hidden" name="month" value="{key}">
<input class="wide" name="name" placeholder="What for, e.g. Car" required>
<select name="kind"><option value="loan">Loan</option><option value="credit">Credit</option></select>
<input name="monthly" inputmode="decimal" placeholder="Per month €" required>
<label class="sub small">Started<input name="start" type="month" value="{key}" required></label>
<label class="sub small">Ends<input name="end" type="month" required></label>
<button>Add loan or credit</button>
<p class="sub small wide">Start is the month of the first payment, end the month of the last one.</p></form>"""
    tabs = [("income", "Money in", income_form), ("spend", "Spent", spend_form), ("bill", "Bill", bill_form), ("debt", "Loan", debt_form), ("owed", "Owed", owed_form)]
    entry = ('<section class="card entry"><div class="seg" role="tablist">'
             + "".join(f'<button type="button" role="tab" data-tab="{k}" class="{"on" if i == 0 else ""}">{label}</button>'
                       for i, (k, label, _f) in enumerate(tabs))
             + "</div>"
             + "".join(f'<div class="pane{" on" if i == 0 else ""}" data-pane="{k}">{f}</div>' for i, (k, _l, f) in enumerate(tabs))
             + "</section>" + TABS_JS)

    # --- spending
    by_cat = {}
    for r in spend_rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount"]
    cat_html = "".join(f"<li><span>{e(c)}</span><b>{eur(v)}</b></li>"
                       for c, v in sorted(by_cat.items(), key=lambda kv: -kv[1]))
    cat_card = f'<section class="card"><h2>Spending by category</h2><ul class="cats">{cat_html}</ul></section>' if by_cat else ""
    entries = "".join(
        f"""<li><div><b>{eur(r['amount'])}</b> <span class="tag">{e(r['category'])}</span>
<small>{datetime.strptime(r['date'], '%Y-%m-%d').strftime('%a %d %b')}{' · ' + e(r['note']) if r['note'] else ''}</small></div>
{delete_button('spending', r['id'], key, 'entry')}</li>""" for r in spend_rows)
    entries_card = f'<section class="card"><h2>Spending</h2><ul class="entries">{entries}</ul></section>' if spend_rows else ""

    month_name = named.strftime("%B %Y")
    reset_form = f"""<form class="reset" method="post" action="/budget/reset"><input type="hidden" name="month" value="{key}">
<button onclick="return confirm('Reset {month_name}? This deletes all spending, income, bills and credit started in {month_name}. A backup copy is saved first.')">Reset {month_name}</button></form>"""
    left = hero + entry
    overview = debts_overview(debt_rows, owed_rows, key)
    right = chart + overview + income_card + entries_card + bills_card + debts_card + owed_card + cat_card + reset_form
    return page("budget", "Budget", head + flash +
                f'<div class="cols"><div class="col-in">{left}</div><div class="col-list">{right}</div></div>')


TABS_JS = """<script>
(function(){
  var card = document.currentScript.previousElementSibling;
  function show(k){
    card.querySelectorAll('[data-tab]').forEach(function(b){ b.classList.toggle('on', b.dataset.tab === k); });
    card.querySelectorAll('[data-pane]').forEach(function(p){ p.classList.toggle('on', p.dataset.pane === k); });
    try { sessionStorage.setItem('budgetTab', k); } catch (err) {}
  }
  card.querySelectorAll('[data-tab]').forEach(function(b){ b.addEventListener('click', function(){ show(b.dataset.tab); }); });
  var saved = null;
  try { saved = sessionStorage.getItem('budgetTab'); } catch (err) {}
  if (saved && card.querySelector('[data-pane="' + saved + '"]')) show(saved);
})();
</script>"""


def read_form(handler):
    """Form fields as {name: first value, name_list: all values} plus uploaded files as {name: (filename, bytes)}."""
    length = int(handler.headers.get("Content-Length", 0))
    raw = handler.rfile.read(length)
    ctype = handler.headers.get("Content-Type", "")
    pairs, files = [], {}
    if ctype.startswith("multipart/form-data"):
        from email.parser import BytesParser
        from email.policy import HTTP
        msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            fname = part.get_filename()
            data = part.get_payload(decode=True) or b""
            if fname is not None:
                files[name] = (fname, data)
                if fname:
                    files.setdefault(name + "_list", []).append((fname, data))
            else:
                pairs.append((name, data.decode(part.get_content_charset() or "utf-8", "replace")))
    else:
        pairs = [(k, v) for k, vs in parse_qs(raw.decode(), keep_blank_values=True).items() for v in vs]
    form = {}
    for k, v in pairs:
        form.setdefault(k, v)
        form.setdefault(k + "_list", []).append(v)
    return form, files


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "MERKUR"

    def log_message(self, fmt, *args):
        if self.path == "/__boot":
            return  # the auto-refresh check, every 1.5 s: too noisy to print
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def send(self, body, status=200, ctype="text/html; charset=utf-8", cookie=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if ctype.startswith(("text/html", "application/json")) else "no-cache")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        if cookie:
            self.send_header("Set-Cookie", cookie + ("; Secure" if self.secure() else ""))
        self.end_headers()
        self.wfile.write(data)

    def send_video(self, f, ctype):
        """Videos in pieces (Range requests): Safari and the iPhone only play a video when the server answers them."""
        size = f.stat().st_size
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        start, end = 0, size - 1
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with f.open("rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = fh.read(min(left, 1 << 20))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    def redirect(self, to, cookie=None):
        self.send_response(303)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        if cookie:
            self.send_header("Set-Cookie", cookie + ("; Secure" if self.secure() else ""))
        self.end_headers()

    def secure(self):
        return isinstance(self.connection, ssl.SSLSocket)

    # ---------- login ----------

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def token(self):
        from .auth import read_cookie
        return read_cookie(self.headers.get("Cookie"))

    def session(self, conn):
        from . import auth
        return auth.session_for(conn, self.token(), self.client_address[0])

    def gate(self, conn, path, query):
        """The session, or None after sending the visitor to log in (or to first-time setup)."""
        from . import auth
        from .account import PUBLIC
        sess = self.session(conn)
        auth.CURRENT.user_id = sess["user_id"] if sess else None
        if sess or path in PUBLIC:
            return sess or False
        if not auth.has_user(conn):
            self.redirect("/setup")
        elif self.command == "GET":
            nxt = path + ("?" + query if query else "")
            self.redirect("/login" + ("" if nxt == "/" else "?next=" + quote(nxt, safe="")))
        else:
            self.send("Logged out. Reload the page and log in.", 401, "text/plain")
        return None

    def same_origin(self):
        """Refuse form posts that come from another website."""
        origin = self.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None
        return urlparse(origin).netloc == self.headers.get("Host", "")

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/__boot":
            return self.send(BOOT, ctype="text/plain")
        host = self.headers.get("Host", "")
        if host.split(":")[0] == "127.0.0.1":
            # Touch ID only works on a name, so the Mac always uses localhost (same app, same data)
            return self.redirect("http://localhost" + host[len("127.0.0.1"):] + self.path)
        if url.path.startswith("/static/"):
            f = (STATIC / url.path[len("/static/"):]).resolve()
            if STATIC in f.parents and f.is_file():
                types = {".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".js": "text/javascript",
                         ".webmanifest": "application/manifest+json",
                         ".ttf": "font/ttf", ".txt": "text/plain"}
                return self.send(f.read_bytes(), ctype=types.get(f.suffix, "application/octet-stream"))
            return self.send("Not found", 404, "text/plain")
        conn = connect()
        try:
            sess = self.gate(conn, url.path, url.query)
            if sess is None:
                return
            if url.path in ("/login", "/setup", "/account"):
                from . import account
                return account.get(self, conn, url.path, q, sess)
        finally:
            conn.close()
        if url.path.startswith("/media/"):
            from .store import MEDIA
            from urllib.parse import unquote
            f = (MEDIA / unquote(url.path[len("/media/"):])).resolve()
            if MEDIA.resolve() in f.parents and f.is_file():
                types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
                         ".webp": "image/webp", ".heic": "image/heic", ".pdf": "application/pdf", ".csv": "text/csv",
                         ".mp4": "video/mp4", ".m4v": "video/x-m4v", ".mov": "video/quicktime", ".webm": "video/webm"}
                ctype = types.get(f.suffix.lower(), "application/octet-stream")
                if ctype.startswith("video/"):
                    return self.send_video(f, ctype)
                return self.send(f.read_bytes(), ctype=ctype)
            return self.send("Not found", 404, "text/plain")
        conn = connect()
        try:
            if url.path == "/budget":
                return self.send(budget_page(conn, q, q.get("msg", [""])[0]))
            from . import pages
            if url.path == "/books/lookup":
                from . import books
                return self.send(json.dumps(books.lookup_json(q.get("isbn", [""])[0])), ctype="application/json")
            if url.path == "/links/lookup":
                from . import links
                return self.send(json.dumps(links.lookup_json(q.get("url", [""])[0], q.get("kind", [""])[0])), ctype="application/json")
            if url.path == "/links/import":
                from . import links
                return self.send(links.import_page(q.get("d", [""])[0]))
            out = pages.get(conn, url.path, q)
            if out is not None:
                return self.send(out)
            self.send("Not found", 404, "text/plain")
        finally:
            conn.close()

    def do_POST(self):
        if not self.same_origin():
            return self.send("Refused: this form came from another site.", 403, "text/plain")
        if self.path.startswith("/passkey/") and self.path != "/passkey/delete":
            try:
                raw = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 65536))
                form, files = json.loads(raw or b"{}"), {}
                if not isinstance(form, dict):
                    raise ValueError
            except ValueError:
                return self.send('{"error": "Bad request."}', 400, "application/json")
        else:
            form, files = read_form(self)
        conn = connect()
        try:
            sess = self.gate(conn, self.path, "")
            if sess is None:
                return
            from . import account
            if account.post(self, conn, self.path, form, sess):
                return
        finally:
            conn.close()
        month = form.get("month", B.period_key(date.today(), B.START_DAY))
        conn = connect()
        try:
            if self.path == "/budget/spend":
                try:
                    amount = B.parse_amount(form.get("amount", ""))
                    d = datetime.strptime(form.get("date") or date.today().isoformat(), "%Y-%m-%d").date()
                except ValueError:
                    return self.redirect(f"/budget?month={month}&msg=Could+not+read+that+amount")
                cat = form.get("category", "other")
                pay = form.get("pay", "0")
                if pay in ("3", "4", "6", "12", "24"):
                    # bought on credit: becomes monthly payments instead of spending today.
                    # Already started (Klarna, 2 of 3 paid): only the parts left count, from this month on.
                    parts = int(pay)
                    done = int(form.get("paid_parts") or 0) if str(form.get("paid_parts") or "0").isdigit() else 0
                    if done >= parts:
                        return self.redirect(f"/budget?month={month}&msg=All+parts+are+already+paid:+add+it+as+Paid+now+instead")
                    left = parts - done
                    name = (form.get("note") or cat)[:80]
                    per_part = amount if form.get("amount_is", "part") != "full" else amount / parts
                    # parts already paid go in the months they were paid, so the plan starts `done` months back
                    conn.execute("INSERT INTO debts(name, kind, total, months, start_month) VALUES (?,?,?,?,?)",
                                 (name, "credit", round(per_part * parts, 2), parts, B.add_months(B.period_key(d, B.START_DAY), -done)))
                    conn.commit()
                    return self.redirect(f"/budget?month={B.period_key(d, B.START_DAY)}")
                conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                             (d.isoformat(), amount, cat if cat in B.CATEGORIES else "other", form.get("note", "")[:200]))
                conn.commit()
                return self.redirect(f"/budget?month={B.period_key(d, B.START_DAY)}")
            if self.path == "/budget/income":
                try:
                    amount = B.parse_amount(form.get("amount", ""))
                    d = datetime.strptime(form.get("date") or date.today().isoformat(), "%Y-%m-%d").date()
                except ValueError:
                    return self.redirect(f"/budget?month={month}&msg=Could+not+read+that+amount")
                src = form.get("source", "other")
                conn.execute("INSERT INTO income(month, date, amount, source, note) VALUES (?,?,?,?,?)",
                             (month, d.isoformat(), amount, src if src in B.INCOME_SOURCES else "other", form.get("note", "")[:200]))
                conn.commit()
                return self.redirect(f"/budget?month={month}")
            if self.path == "/budget/bill":
                try:
                    amount = B.parse_amount(form.get("amount", ""))
                except ValueError:
                    return self.redirect(f"/budget?month={month}&msg=Could+not+read+that+amount")
                conn.execute("INSERT INTO bills(month, name, amount) VALUES (?,?,?)",
                             (month, (form.get("name") or "Bill")[:80], amount))
                conn.commit()
                return self.redirect(f"/budget?month={month}")
            if self.path == "/budget/debt":
                try:
                    monthly = B.parse_amount(form.get("monthly", ""))
                    start = form.get("start") or month
                    end = form.get("end") or ""
                    datetime.strptime(start + "-01", "%Y-%m-%d")
                    datetime.strptime(end + "-01", "%Y-%m-%d")
                    months = B.months_between(start, end) + 1  # start and end months both have a payment
                    total = round(monthly * months, 2)
                    if not 1 <= months <= 600 or monthly <= 0:
                        raise ValueError
                except ValueError:
                    return self.redirect(f"/budget?month={month}&msg=Check+the+monthly+amount+and+that+the+end+is+after+the+start")
                kind = form.get("kind") if form.get("kind") in B.DEBT_KINDS else "loan"
                conn.execute("INSERT INTO debts(name, kind, total, months, start_month) VALUES (?,?,?,?,?)",
                             ((form.get("name") or B.DEBT_KINDS[kind])[:80], kind, total, months, start))
                conn.commit()
                return self.redirect(f"/budget?month={month}")
            if self.path in ("/budget/owed", "/budget/owed/pay", "/budget/owed/set"):
                try:
                    amount = B.parse_amount(form.get("amount", ""))
                except ValueError:
                    return self.redirect(f"/budget?month={month}&msg=Could+not+read+that+amount")
                if self.path == "/budget/owed":
                    conn.execute("INSERT INTO owed(name, base) VALUES (?,?)", ((form.get("name") or "Family")[:80], amount))
                else:
                    row = next((r for r in owed_list(conn) if str(r["id"]) == form.get("id")), None)
                    if not row:
                        return self.redirect(f"/budget?month={month}")
                    if self.path == "/budget/owed/set":
                        conn.execute("UPDATE owed SET base=? WHERE id=?", (round(amount + row["paid"], 2), row["id"]))
                    else:
                        try:
                            d = datetime.strptime(form.get("date") or date.today().isoformat(), "%Y-%m-%d").date()
                        except ValueError:
                            d = date.today()
                        sid = conn.execute("INSERT INTO spending(date, amount, category, note) VALUES (?,?,?,?)",
                                           (d.isoformat(), amount, "paying back", f"Paid back {row['name']}"[:200])).lastrowid
                        conn.execute("INSERT INTO owed_payments VALUES (?,?)", (row["id"], sid))
                        month = B.period_key(d, B.START_DAY)
                conn.commit()
                return self.redirect(f"/budget?month={month}")
            if self.path == "/budget/reset":
                from .db import reset_month
                reset_month(conn, month)
                return self.redirect(f"/budget?month={month}&msg=Month+reset.+A+backup+was+saved+in+data/backups.")
            if self.path == "/budget/delete":
                table = {"spending": "spending", "income": "income", "bill": "bills", "debt": "debts", "owed": "owed"}.get(form.get("kind"), "spending")
                if table == "owed":
                    conn.execute("DELETE FROM owed_payments WHERE owed_id=?", (int(form.get("id", 0)),))
                conn.execute(f"DELETE FROM {table} WHERE id=?", (int(form.get("id", 0)),))
                conn.commit()
                return self.redirect(f"/budget?month={month}")
            from . import pages
            to = pages.post(conn, self.path, form, files)
            if to:
                return self.redirect(to)
            self.send("Not found", 404, "text/plain")
        finally:
            conn.close()


class ToHttps(BaseHTTPRequestHandler):
    """Plain http on the phone's port: send the browser to the secure address."""

    def handle_one_request(self):
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if not self.parse_request():
                return
        except OSError:
            return
        self.send_response(301)
        self.send_header("Location", self.server.https_base + self.path)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):
        pass


class Server(ThreadingHTTPServer):
    """With tls set, speaks https, and answers plain http with a redirect to it."""
    tls = None
    https_base = ""

    def finish_request(self, request, client_address):
        if not self.tls:
            return super().finish_request(request, client_address)
        request.settimeout(30)
        try:
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if first != b"\x16":  # not a TLS hello
            return ToHttps(request, client_address, self)
        try:
            wrapped = self.tls.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return  # e.g. the phone doesn't trust the certificate yet
        try:
            self.RequestHandlerClass(wrapped, client_address, self)
        finally:
            try:
                wrapped.close()
            except OSError:
                pass


def tailscale_ip():
    """The Mac's Tailscale address, so the phone can reach the app over the private network only."""
    for cli in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if shutil.which(cli) or Path(cli).exists():
            try:
                out = subprocess.run([cli, "ip", "-4"], capture_output=True, text=True, timeout=5).stdout.strip()
                if out:
                    return out.splitlines()[0]
            except (OSError, subprocess.SubprocessError):
                pass
    return None


def _start_phone_server(ts):
    """Listen on the Tailscale address (https with MERKUR's own certificate). True if it worked."""
    try:
        srv = Server((ts, PORT), Handler)
    except OSError as err:
        print(f"Could not listen on {ts}:{PORT}: {err}")
        return False
    phone_url = f"http://{ts}:{PORT}"
    if os.environ.get("MERKUR_HTTPS", "1") != "0":
        from . import tls
        name = tls.tailscale_name()
        ctx = tls.ensure(name, ts)
        if ctx:
            srv.tls = ctx
            srv.https_base = phone_url = f"https://{name}:{PORT}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"On your phone (Tailscale on): {phone_url}")
    return True


def _wait_for_tailscale():
    """MERKUR may start before Tailscale is up (after a restart or sleep); keep trying so the phone gets in later."""
    while True:
        time.sleep(30)
        ts = tailscale_ip()
        if ts and _start_phone_server(ts):
            return


def _stop(signum, frame):
    raise KeyboardInterrupt


def main():
    from . import pages
    conn = connect()
    pages.init(conn)
    from . import auth, passkey
    auth.init(conn)
    passkey.init(conn)
    from . import drop
    drop.start()  # files JSON dropped in data/inbox/ (see drop.py)
    for (iid,) in conn.execute("SELECT id FROM inbox WHERE status='new'").fetchall():
        pages.start_processing(iid)  # whatever was waiting when MERKUR stopped
    conn.close()
    try:
        local = Server(("127.0.0.1", PORT), Handler)
    except OSError as err:
        print(f"Could not listen on 127.0.0.1:{PORT}: {err}")
        sys.exit(1)
    print(f"MERKUR is running. On this Mac: http://localhost:{PORT}")
    if os.environ.get("MERKUR_DEMO"):
        print("Demo mode: fake data, this Mac only (no Tailscale address).")
    elif not (_ts := os.environ.get("MERKUR_TAILSCALE_IP") or tailscale_ip()) or not _start_phone_server(_ts):
        print("Tailscale address not found yet, so only this Mac can open it. MERKUR keeps checking and opens the phone address once Tailscale is on.")
        threading.Thread(target=_wait_for_tailscale, daemon=True).start()
    if RELOAD:
        signal.signal(signal.SIGTERM, _stop)  # how merkur.reloader asks for a clean stop
    if not RELOAD:
        print("Press Ctrl+C to stop.")
    try:
        local.serve_forever()
    except KeyboardInterrupt:
        if not RELOAD:
            print("\nStopped.")


if __name__ == "__main__":
    main()
