"""Home: a greeting, today's money, what to do next, and a little of everything else."""
from datetime import date, datetime

from . import bar
from . import budget as B
from . import store as S
from .server import e, eur, page


def greeting(now):
    h = now.hour
    return "Good night" if h < 5 else "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"


def month_name(key):
    return datetime.strptime(key + "-01", "%Y-%m-%d").strftime("%B %Y")


ICONS = {'debt': '<path d="M3 7h18v10H3zM3 10.5h18M7 14.5h3"/>', 'wish': '<path d="M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0 1 12 7.6 4.3 4.3 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z"/>', 'tool': '<path d="M14.5 6.5a4 4 0 0 0 5 5L12 19a2.1 2.1 0 0 1-3-3l7.5-7.5zM14.5 6.5l3-3"/>', 'glass': '<path d="M5 4h14l-7 8zM12 12v7M8 20h8"/>', 'todo': '<path d="M4 6.5l1.8 1.8L9 5M4 12.5l1.8 1.8L9 11M4 18.5l1.8 1.8L9 17M12.5 7h7.5M12.5 13h7.5M12.5 19h7.5"/>', 'gro': '<path d="M3 4h2.2l2.3 11h10.8l2-8H6.4"/><circle cx="9.5" cy="19.5" r="1.4"/><circle cx="17" cy="19.5" r="1.4"/>', 'inbox': '<path d="M3 13l2.5-8h13L21 13v6H3zM3 13h5l1.5 2.5h5L16 13h5"/>', 'book': '<path d="M4 5.5C6.5 4.5 9.5 4.5 12 6c2.5-1.5 5.5-1.5 8-.5V19c-2.5-1-5.5-1-8 .5-2.5-1.5-5.5-1.5-8-.5zM12 6v13.5"/>'}


def ico(k):
    return f'<svg class="hm-ico" viewBox="0 0 24 24" aria-hidden="true">{ICONS[k]}</svg>'


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def photo(name, cls=""):
    from .pages import media_url
    return f'<img class="{cls}" src="{media_url(name)}" alt="" loading="lazy">' if name else ""


# ---------- pieces ----------

def money_tile(conn, today):
    from .pages import today_numbers
    t = today_numbers(conn)
    if not t:
        return ('<a class="hm-tile hm-money" href="/budget"><h2>This month</h2><div class="hm-big quiet">No income yet</div>'
                '<p class="sub">Add this month\'s pay in Budget to see your daily allowance.</p></a>'), None
    first, last = B.period(t.month, B.START_DAY)
    days = (last - first).days + 1
    time_pct = min(100, round(100 * ((today - first).days + 0.5) / days))
    spent = t.spent_before + t.spent_today
    spent_pct = min(100, round(100 * spent / t.flexible)) if t.flexible > 0 else 100
    if t.over_by:
        big, state = f'<div class="hm-big over">{eur(-t.over_by)}</div>', "over budget this month"
    else:
        big, state = f'<div class="hm-big">{eur(t.free_now)}</div>', "left to spend this month"
    pace = ("ahead of the month, slow down a little" if spent_pct > time_pct + 5 else "on track" if spent_pct >= time_pct - 5
            else "well under pace, nice")
    today_txt = ("Nothing left for today" if t.over_by
                 else f'<b class="over">{eur(-t.left_today)} over</b> today\'s {eur(t.allowance)}' if t.left_today < 0
                 else f'<b class="plus">{eur(t.left_today)}</b> left today of {eur(t.allowance)}')
    return (f'<a class="hm-tile hm-money" href="/budget"><h2>{e(month_name(t.month))} · {plural(t.days_left, "day")} to payday</h2>'
            f'{big}<p class="sub">{state}</p>'
            f'<div class="hm-meter" title="Spent {spent_pct}% · month {time_pct}% gone"><span style="width:{spent_pct}%"></span><i style="left:{time_pct}%"></i></div>'
            f'<p class="hm-pace"><span class="hm-today">{today_txt}</span><span>Spent {spent_pct}% with {time_pct}% of the month gone: {pace}.</span></p></a>'), t


def todo_order(it, today):
    due = it.get("due") or ""
    late = 0 if due and due < today else 1 if due == today else 2
    prio = {"high": 0, "normal": 1, "low": 2}.get(it.get("priority"), 1)
    return (late, prio, due or "9999", it["id"])


def todo_card(todos, today):
    open_ = sorted([t for t in todos if not t.get("done")], key=lambda it: todo_order(it, today))
    if not open_:
        return '<section class="card hm-todo"><h2>Up next</h2><p class="hm-empty">Nothing to do. Enjoy it.</p><a class="hm-more" href="/todo">Add a task →</a></section>'
    rows = ""
    for it in open_[:6]:
        due = it.get("due") or ""
        when = ('<em class="late">late</em>' if due and due < today else '<em class="today">today</em>' if due == today
                else f'<small>{datetime.strptime(due, "%Y-%m-%d").strftime("%d %b")}</small>' if due else "")
        flag = '<i class="hm-prio" title="High priority"></i>' if it.get("priority") == "high" else ""
        rows += (f'<li class="check-row"><form method="post" action="/todo/toggle"><input type="hidden" name="id" value="{it["id"]}">'
                 f'<input type="hidden" name="back" value="/"><button class="tick" aria-label="Tick"></button></form>'
                 f'<a href="/todo?edit={it["id"]}"><span>{flag}{e(str(it.get("title") or ""))}</span>{when}</a></li>')
    more = len(open_) - 6
    return (f'<section class="card hm-todo"><h2>Up next · {len(open_)} open</h2><ul class="checklist">{rows}</ul>'
            f'<a class="hm-more" href="/todo">{"All " + str(len(open_)) + " in To Do" if more > 0 else "Open To Do"} →</a></section>')


def debts_card(conn, key):
    rows = conn.execute("SELECT name, kind, total, months, start_month FROM debts").fetchall()
    active = []
    for r in rows:
        end = B.add_months(r["start_month"], r["months"] - 1)
        if end < key:
            continue
        left_n = r["months"] - max(B.months_between(r["start_month"], key), 0)
        active.append({"name": r["name"], "kind": r["kind"], "left_n": left_n, "end": end,
                       "pay": round(r["total"] / r["months"], 2), "owed": B.debt_status(r["total"], r["months"], r["start_month"], key)[1]
                       + B.debt_payment(r["total"], r["months"], r["start_month"], key)})
    if not active:
        return ""
    active.sort(key=lambda d: (d["end"], -d["pay"]))
    nxt = active[0]
    monthly = sum(B.debt_payment(r["total"], r["months"], r["start_month"], key) for r in rows)
    owed = sum(d["owed"] for d in active)
    free = max(d["end"] for d in active)
    same_end = [d for d in active if d["end"] == nxt["end"]]
    frees = sum(d["pay"] for d in same_end)
    names = ", ".join(dict.fromkeys(d["name"] for d in same_end))
    return (f'<a class="card hm-debt" href="/budget"><h2>Paying off</h2>'
            f'<p class="hm-lead">Next to finish: <b>{e(names)}</b></p>'
            f'<p class="sub">{"Last payment this month" if nxt["left_n"] <= 1 else plural(nxt["left_n"], "payment") + " left"}, '
            f'then {eur(frees)} a month is yours again from {e(month_name(B.add_months(nxt["end"], 1)))}.</p>'
            f'<dl class="stats"><div><dt>This month</dt><dd>{eur(monthly)}</dd></div><div><dt>Still owed</dt><dd>{eur(owed)}</dd></div>'
            f'<div><dt>Loans and credits</dt><dd>{len(active)}</dd></div><div><dt>Debt free</dt><dd>{e(datetime.strptime(free + "-01", "%Y-%m-%d").strftime("%b %Y"))}</dd></div></dl></a>')



STAT_ICONS = {
    "owed": '<path d="M3 7h18v10H3zM3 10.5h18M7 14.5h3"/>',
    "free": '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
    "pay": '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "todo": '<path d="M4 6.5l1.8 1.8L9 5M4 12.5l1.8 1.8L9 11M4 18.5l1.8 1.8L9 17M12.5 7h7.5M12.5 13h7.5M12.5 19h7.5"/>',
}


def debt_totals(conn, key):
    """(still owed, debt-free month 'YYYY-MM') over the loans and credits still running, or (0, None)."""
    owed, free = 0.0, None
    for r in conn.execute("SELECT total, months, start_month FROM debts").fetchall():
        end = B.add_months(r["start_month"], r["months"] - 1)
        if end < key:
            continue
        owed += (B.debt_status(r["total"], r["months"], r["start_month"], key)[1]
                 + B.debt_payment(r["total"], r["months"], r["start_month"], key))
        free = max(free or end, end)
    return owed, free


def stat_bar(conn, key, t, open_todos):
    """The glossy strip under the tiles: still owed, debt free, days to payday, open to-dos."""
    owed, free = debt_totals(conn, key)
    days = t.days_left if t else None
    cells = [("owed", eur(owed) if free else "0 €", "Still owed", "/budget"),
             ("free", datetime.strptime(free + "-01", "%Y-%m-%d").strftime("%b %Y") if free else "Now", "Debt free", "/budget"),
             ("pay", plural(days, "day") if days is not None else "–", "To payday", "/budget"),
             ("todo", str(len(open_todos)), "Open to-dos", "/todo")]
    return '<section class="statbar">' + "".join(
        f'<a href="{href}"><span class="st-ico"><svg viewBox="0 0 24 24" aria-hidden="true">{STAT_ICONS[k]}</svg></span>'
        f'<span><div class="st-num">{e(num)}</div><div class="st-lbl">{label}</div></span></a>'
        for k, num, label, href in cells) + '</section>'


def wish_card(conn):
    from .pages import people
    wishes = [w for w in S.list_kind(conn, "wishlist") if (w.get("status") or "wanted") in ("wanted", "waiting for sale")]
    names = [n for _i, n in people(conn)]
    if not wishes:
        who = " and ".join(names) if names else "you"
        return (f'<section class="card hm-wish"><h2>Wishlist</h2><p class="hm-empty">No wishes yet for {e(who)}.</p>'
                '<a class="hm-more" href="/wishlist">Add something you want →</a></section>')
    wishes.sort(key=lambda w: -(w.get("desire") or 0))
    cols = ""
    for n in names + ["shared"]:
        mine = [w for w in wishes if (w.get("who") or "shared") == n][:3]
        if not mine:
            continue
        items = "".join(
            f'<a class="hm-wish-row" href="/wishlist?edit={w["id"]}">{photo(w.get("photo")) or "<span class=hm-ph></span>"}'
            f'<span><b>{e(str(w.get("name") or ""))}</b><small>{eur(w["price"]) if w.get("price") is not None else ""}'
            f'{" · " + str(w["desire"]) + "/10" if w.get("desire") else ""}</small></span></a>' for w in mine)
        cols += f'<div><h3>{e(n if n == "shared" else n + chr(8217) + "s")}</h3>{items}</div>'
    return f'<section class="card hm-wish"><h2>Most wanted</h2><div class="hm-wish-cols">{cols}</div><a class="hm-more" href="/wishlist">All wishes →</a></section>'


def books_card(conn):
    books = sorted(S.list_kind(conn, "books"), key=lambda b: -b["id"])
    if not books:
        return ""
    have = sum(1 for b in books if b.get("status") != "want")
    want = len(books) - have
    covers = "".join(f'<a href="/books/{b["id"]}" title="{e(str(b.get("name") or ""))}">'
                     f'{photo(b.get("photo")) or "<span class=hm-cover-blank>" + e(str(b.get("name") or "?")[:1]) + "</span>"}</a>'
                     for b in books[:6])
    last = books[0]
    return (f'<section class="card hm-books"><h2>Bookshelf · {have} on the shelf{f", {want} to buy" if want else ""}</h2>'
            f'<div class="hm-covers">{covers}</div>'
            f'<p class="sub">Latest: <a href="/books/{last["id"]}"><b>{e(str(last.get("name") or ""))}</b></a>'
            f'{" by " + e(str(last["author"])) if last.get("author") else ""}</p></section>')


def project_card(conn, today):
    projects = S.list_kind(conn, "projects")
    order = {"in progress": 0, "planning": 1, "paused": 2, "idea": 3}
    live = sorted([p for p in projects if p.get("status") in order], key=lambda p: (order[p["status"]], p.get("deadline") or "9999"))
    if not live:
        return ('<section class="card hm-proj"><h2>Workshop</h2><p class="hm-empty">No project on the bench right now.</p>'
                '<a class="hm-more" href="/projects?new=1">Start a project →</a></section>')
    p = live[0]
    bits = []
    if p.get("next"):
        bits.append(f'<p class="hm-next">Next step: <b>{e(str(p["next"]))}</b></p>')
    if p.get("deadline"):
        n = (datetime.strptime(p["deadline"], "%Y-%m-%d").date() - date.fromisoformat(today)).days
        bits.append(f'<p class="sub">{"Target was " + plural(-n, "day") + " ago" if n < 0 else "Target in " + plural(n, "day")}</p>')
    if p.get("budget") is not None:
        pct = min(100, round(100 * (p.get("spent") or 0) / p["budget"])) if p["budget"] else 0
        bits.append(f'<div class="hm-meter small"><span style="width:{pct}%"></span></div><p class="sub small">{eur(p.get("spent") or 0)} of {eur(p["budget"])}</p>')
    others = f'<a class="hm-more" href="/projects">{plural(len(live) - 1, "more project")} →</a>' if len(live) > 1 else '<a class="hm-more" href="/projects">Workshop →</a>'
    cover = photo(p.get("photo"), "hm-banner") or f'<div class="hm-banner blank">{e(str(p.get("name") or "?")[:1].upper())}</div>'
    return (f'<section class="card hm-proj"><h2>On the bench · {e(p["status"])}</h2><a href="/projects/{p["id"]}" class="hm-proj-link">{cover}'
            f'<h3>{e(str(p.get("name") or ""))}</h3></a>{"".join(bits)}{others}</section>')


def drink_card(conn, today):
    rows = bar.bar_rows(conn)
    have = {k for k, (h, _c) in rows.items() if h}
    customs = [k for k, (_h, c) in rows.items() if c]
    drinks = []
    for c in bar.cocktails(conn, False):
        ks = bar.needs(c.get("ingredients"), customs)
        if ks:
            drinks.append((c, [k for k in ks if not bar.has(k, have)]))
    if not drinks:
        return ""
    can = [d for d in drinks if not d[1]]
    pool = can or sorted(drinks, key=lambda d: len(d[1]))[:max(12, len(drinks) // 4)] if have else (can or drinks)
    pool = sorted(pool, key=lambda d: str(d[0].get("title")))
    c, missing = pool[date.fromisoformat(today).toordinal() % len(pool)]
    lines = [l.strip() for l in str(c.get("ingredients") or "").splitlines() if l.strip()][:6]
    info = " · ".join(x for x in (c.get("glass"), c.get("garnish") and "garnish: " + c["garnish"]) if x)
    if can:
        head = f"Tonight's drink · you can make {len(can)}"
        foot = ""
    elif have:
        head = "Tonight's drink"
        foot = f'<p class="sub small">Missing: {e(", ".join(bar.label(m) for m in missing))}</p>'
    else:
        head = "Drink of the day"
        foot = '<p class="sub small"><a href="/cocktails?show=bar">Tick your bottles in My bar</a> and this picks one you can make.</p>'
    pic = photo(c.get("photo"), "hm-drink-pic")
    return (f'<section class="card hm-drink"><h2>{head}</h2><a class="hm-drink-link" href="{e(c["href"])}">{pic}'
            f'<div><h3>{e(str(c.get("title") or ""))}</h3>{f"<p class=sub>{e(info)}</p>" if info else ""}'
            f'<ul>{"".join("<li>" + e(l) + "</li>" for l in lines)}</ul></div></a>{foot}</section>')


def extras(conn):
    from .pages import target_link
    out = ""
    notes = [n for n in S.list_kind(conn, "notes") if n.get("pinned")]
    if notes:
        out += ('<section class="card"><h2>Pinned notes</h2><ul class="entries">' + "".join(
            f'<li><div><a href="/notes/{n["id"]}"><b>{e(str(n.get("title") or "Note"))}</b></a><small>{e(str(n.get("body") or "")[:120])}</small></div></li>'
            for n in notes[:4]) + "</ul></section>")
    recent = conn.execute("SELECT * FROM inbox WHERE status='filed' ORDER BY id DESC LIMIT 4").fetchall()
    if recent:
        out += ('<section class="card"><h2>Recently filed</h2><ul class="entries">' + "".join(
            f'<li><div>{e((r["text"] or r["url"] or r["file_name"])[:90])}<small>in <a href="{target_link(r["target"])[0]}">{target_link(r["target"])[1]}</a></small></div></li>'
            for r in recent) + "</ul></section>")
    return out


def phone_tiles(conn, key, waiting):
    """Extra big-number tiles that stand in for the cards on a phone."""
    def tile(href, title, icon, num, sub):
        return (f'<a class="hm-tile hm-phone" href="{href}"><h2>{title}</h2>{ico(icon)}'
                f'<div class="hm-num">{num}</div><p class="sub">{sub}</p></a>')
    out = ""
    if waiting:
        books = sum(1 for b in S.list_kind(conn, "books") if b.get("status") != "want")
        out += tile("/books", "Books", "book", books, "on the shelf")
    else:
        out += tile("/inbox", "Inbox", "inbox", 0, "all clear")
    rows = conn.execute("SELECT name, total, months, start_month FROM debts").fetchall()
    monthly = sum(B.debt_payment(r["total"], r["months"], r["start_month"], key) for r in rows)
    live = sorted((B.add_months(r["start_month"], r["months"] - 1), r["name"]) for r in rows
                  if B.add_months(r["start_month"], r["months"] - 1) >= key)
    out += tile("/budget", "Paying off", "debt", f"{round(monthly):,}".replace(",", ".") + " €",
                f"{e(live[0][1])} ends next" if live else "debt free")
    wishes = [w for w in S.list_kind(conn, "wishlist") if (w.get("status") or "wanted") in ("wanted", "waiting for sale")]
    out += tile("/wishlist", "Wishlist", "wish", len(wishes), "things wanted")
    active = [p for p in S.list_kind(conn, "projects") if p.get("status") == "in progress"]
    out += tile("/projects", "Workshop", "tool", len(active), "in progress")
    rows_b = bar.bar_rows(conn)
    have = {k for k, (h, _c) in rows_b.items() if h}
    customs = [k for k, (_h, c) in rows_b.items() if c]
    can = 0
    for c in bar.cocktails(conn, False):
        ks = bar.needs(c.get("ingredients"), customs)
        if ks and all(bar.has(k, have) for k in ks):
            can += 1
    out += tile("/cocktails?show=bar", "Cocktails", "glass", can, "you can make")
    return out


# ---------- the page ----------

def home_page(conn):
    from .pages import me
    now = datetime.now()
    today = now.date()
    iso = today.isoformat()
    name = me(conn)
    todos = S.list_kind(conn, "todo")
    groceries = [g for g in S.list_kind(conn, "groceries") if not g.get("bought")]
    waiting = conn.execute("SELECT COUNT(*) FROM inbox WHERE status='review'").fetchone()[0]
    open_todos = [t for t in todos if not t.get("done")]
    late = sum(1 for t in open_todos if t.get("due") and t["due"] < iso)
    due_today = sum(1 for t in open_todos if t.get("due") == iso)
    high = sum(1 for t in open_todos if t.get("priority") == "high")

    money, t = money_tile(conn, today)
    facts = []
    if t:
        facts.append(f"{eur(t.left_today)} to spend today" if t.left_today >= 0 and not t.over_by
                     else "the whole month's money spent" if t.over_by else f"spent {eur(-t.left_today)} over today's allowance")
    if late or due_today:
        facts.append(", ".join(x for x in [f"{late} late" if late else "", f"{due_today} due today" if due_today else ""] if x) + " on your list")
    elif high:
        facts.append(plural(high, "important task") + " waiting")
    facts.append(plural(len(groceries), "thing") + " to buy" if groceries else "an empty grocery list")
    if waiting:
        facts.append(f"{waiting} in the Inbox")
    summary = ("You have " + ", ".join(facts[:-1]) + (" and " if len(facts) > 1 else "") + facts[-1] + ".") if facts else ""

    hello = (f'<section class="hm-hello"><div><p class="hm-date">{today.strftime("%A, %d %B")}</p>'
             f'<h1>{greeting(now)}{", " + e(name) if name else ""}</h1><p class="hm-summary">{e(summary)}</p></div>'
             '<form class="hm-quick" method="post" action="/inbox/add" enctype="multipart/form-data">'
             '<input name="text" placeholder="Drop anything: \'spent 8 on coffee\', a link, an idea" autocomplete="off">'
             '<label class="hm-file" title="Attach a photo or file"><input type="file" name="file">'
             '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.5 12.6 20.9a5.5 5.5 0 0 1-7.8-7.8L13.3 4.6a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8"/></svg></label>'
             '<button>Send</button></form></section>')

    gro_names = ", ".join(str(g.get("name") or "") for g in groceries[:3]) + ("…" if len(groceries) > 3 else "")
    key = B.period_key(today, B.START_DAY)
    tiles = (money
             + f'<a class="hm-tile" href="/todo"><h2>To Do</h2>{ico("todo")}<div class="hm-num">{len(open_todos)}</div>'
               f'<p class="sub">{f"{late} late · " if late else ""}{high} high priority</p></a>'
             + f'<a class="hm-tile" href="/groceries"><h2>Groceries</h2>{ico("gro")}<div class="hm-num">{len(groceries)}</div>'
               f'<p class="sub">{e(gro_names) if groceries else "Nothing to buy"}</p></a>'
             + (f'<a class="hm-tile hm-alert" href="/inbox"><h2>Inbox</h2>{ico("inbox")}<div class="hm-num">{waiting}</div><p class="sub">waiting for you</p></a>' if waiting
                else f'<a class="hm-tile" href="/books"><h2>Books</h2>{ico("book")}<div class="hm-num">{sum(1 for b in S.list_kind(conn, "books") if b.get("status") != "want")}</div><p class="sub">on the shelf</p></a>')
             + phone_tiles(conn, key, waiting))

    cards = (todo_card(todos, iso) + debts_card(conn, key) + wish_card(conn) + project_card(conn, iso)
             + books_card(conn) + drink_card(conn, iso) + extras(conn))
    body = HOME_CSS + hello + f'<div class="hm-tiles">{tiles}</div>' + stat_bar(conn, key, t, open_todos) + f'<div class="hm-grid">{cards}</div>' + MASONRY_JS + HOME_JS
    return page("home", "Home", body)


# Home cards in even columns: each card, in order, goes to the shortest column; redone when the window width changes.
# (CSS multi-column was dropped: Safari left a column empty and pushed glass cards out of line.)
MASONRY_JS = """<script>
(function(){
  var grid = document.querySelector('.hm-grid');
  if (!grid) return;
  var cards = Array.prototype.slice.call(grid.querySelectorAll('.card'));
  var last = 0;
  function layout(){
    var w = grid.clientWidth, n = w >= 1900 ? 4 : w >= 1050 ? 3 : w >= 640 ? 2 : 1;
    if (n === last) return;
    last = n;
    grid.innerHTML = '';
    grid.classList.toggle('hm-masonry', n > 1);
    if (n === 1) { cards.forEach(function(c){ grid.appendChild(c); }); return; }
    var cols = [];
    for (var i = 0; i < n; i++) { var c = document.createElement('div'); c.className = 'hm-col'; grid.appendChild(c); cols.push(c); }
    cards.forEach(function(card){
      var low = cols.reduce(function(a, b){ return b.offsetHeight < a.offsetHeight ? b : a; });
      low.appendChild(card);
    });
  }
  layout();
  var t; window.addEventListener('resize', function(){ clearTimeout(t); t = setTimeout(layout, 120); });
  window.addEventListener('load', function(){ last = 0; layout(); });
})();
</script>"""

HOME_CSS = """<style>
.hm-hello{display:flex;align-items:flex-end;justify-content:space-between;gap:24px;padding:8px 2px 4px}
.hm-hello h1{font-size:40px;margin:0}
.hm-date{margin:0 0 2px;color:var(--red);font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.06em}
.hm-summary{margin:6px 0 0;color:var(--quiet);max-width:62ch}
.hm-quick{display:flex;gap:8px;align-items:center;flex:0 1 520px;background:var(--card);border-radius:14px;padding:6px}
.hm-quick input[name=text]{flex:1;background:none;min-width:0}
.hm-quick input[name=text]:focus{box-shadow:none}
.hm-quick button{width:auto;min-height:40px;padding:0 18px}
.hm-file{display:flex;cursor:pointer;color:var(--quiet);padding:6px}.hm-file:hover{color:var(--ink)}
.hm-file input{display:none}.hm-file.on{color:var(--accent)}
.hm-file svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.hm-tiles{display:grid;grid-template-columns:minmax(0,2fr) repeat(3,minmax(0,1fr));gap:14px}
.hm-tile{background:var(--card);border-radius:var(--r);padding:18px;text-decoration:none;display:flex;flex-direction:column;transition:background .15s;min-width:0;position:relative}
.hm-ico{position:absolute;top:16px;right:16px;width:26px;height:26px;fill:none;stroke:var(--red);stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;opacity:.9}
.hm-tile:hover,a.card:hover{background:#242426}
.hm-tile .sub{font-size:15px;overflow:hidden;text-overflow:ellipsis}
.hm-num{font-size:40px;font-weight:700;letter-spacing:-.03em;font-variant-numeric:tabular-nums;margin-top:auto}
.hm-alert .hm-num{color:var(--red)}
.hm-phone{display:none}
.hm-big{font-size:46px;font-weight:700;letter-spacing:-.035em;color:var(--accent);font-variant-numeric:tabular-nums;line-height:1.1}
.hm-big.over{color:var(--bad)}.hm-big.quiet{color:var(--quiet);font-size:30px}
.hm-meter{position:relative;height:8px;border-radius:4px;background:var(--card2);margin:14px 0 10px}
.hm-meter span{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:var(--accent)}
.hm-meter i{position:absolute;top:-4px;bottom:-4px;width:2px;margin-left:-1px;background:var(--ink);border-radius:1px}
.hm-meter.small{height:6px;margin:10px 0 4px}
.hm-pace{margin:0;font-size:15px;display:flex;flex-direction:column;gap:2px}.hm-pace span{color:var(--quiet);font-size:13px}.hm-pace .hm-today{color:var(--ink);font-size:15px}
.hm-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:14px;align-items:start}
.hm-grid.hm-masonry{display:flex;align-items:flex-start}
.hm-col{flex:1;min-width:0;display:flex;flex-direction:column;gap:14px}
.hm-grid .card{display:flex;flex-direction:column;min-width:0;margin:0;width:100%}
a.card{text-decoration:none;transition:background .15s}
.hm-more{margin-top:12px;color:var(--red);text-decoration:none;font-size:15px}.hm-more:hover{text-decoration:underline}
.hm-empty{margin:4px 0 0;color:var(--quiet)}
.hm-prio{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--red);margin-right:8px;vertical-align:middle}
.hm-lead{margin:0;font-size:19px}
.hm-debt .stats{grid-template-columns:1fr 1fr}
.hm-wish-cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px}
.hm-wish h3{margin:0 0 6px;font-size:15px}
.hm-wish-row{display:flex;gap:10px;align-items:center;padding:6px 0;text-decoration:none}
.hm-wish-row img,.hm-ph{width:44px;height:44px;border-radius:10px;object-fit:cover;background:var(--card2);flex:none}
.hm-wish-row span{display:flex;flex-direction:column;min-width:0}.hm-wish-row b{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.hm-wish-row small{color:var(--quiet);font-size:13px}
.hm-covers{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:10px;margin-bottom:10px}
.hm-covers a{display:block;aspect-ratio:2/3;border-radius:6px;overflow:hidden;background:var(--card2);box-shadow:0 4px 12px rgba(0,0,0,.5);transition:transform .15s}
.hm-covers a:hover{transform:translateY(-3px)}
.hm-covers img{width:100%;height:100%;object-fit:cover;display:block}
.hm-cover-blank{display:flex;height:100%;align-items:center;justify-content:center;font-size:22px;color:var(--quiet)}
.hm-books .sub a{text-decoration:none}
.hm-proj-link{text-decoration:none}
.hm-banner{width:100%;aspect-ratio:16/8;object-fit:cover;border-radius:12px;display:block;background:var(--card2)}
.hm-banner.blank{display:flex;align-items:center;justify-content:center;font-size:40px;font-weight:700;color:var(--quiet)}
.hm-proj h3,.hm-drink h3{margin:10px 0 2px;font-size:20px}
.hm-next{margin:6px 0 0}
.hm-drink-link{display:flex;gap:14px;text-decoration:none}
.hm-drink-pic{width:96px;height:120px;object-fit:cover;border-radius:12px;flex:none}
.hm-drink h3{margin-top:0}
.hm-drink ul{margin:8px 0 0;padding:0 0 0 18px;color:var(--ink);font-size:15px}
.hm-drink li::marker{color:var(--red)}
@media (max-width:1100px){.hm-tiles{grid-template-columns:repeat(3,minmax(0,1fr))}.hm-money{grid-column:1/-1}}
@media (max-width:720px){
.hm-hello{flex-direction:column;align-items:stretch;gap:14px}
.hm-summary,.hm-pace span:not(.hm-today),.hm-grid .card:not(.hm-todo){display:none}
.hm-phone{display:flex}
.hm-tiles{grid-template-columns:repeat(2,minmax(0,1fr))}
.hm-ico{display:block!important;top:14px;right:14px;width:22px;height:22px}
.hm-tile h2{font-size:12px}
.hm-num{font-size:36px;margin-top:14px}
.hm-todo li:nth-child(n+4){display:none}
.hm-hello h1{font-size:32px}
.hm-quick{flex-basis:auto}
.hm-tiles{gap:10px}

.hm-tile{padding:14px}
.hm-tile .sub{font-size:13px;white-space:nowrap}
.hm-big{font-size:40px}
.hm-grid{grid-template-columns:1fr;gap:12px}.hm-col{gap:12px}
}
</style>"""

HOME_JS = """<script>
(function(){
  var f = document.querySelector('.hm-file input');
  if (f) f.addEventListener('change', function(){ f.parentNode.classList.toggle('on', !!f.files.length); f.parentNode.title = f.files.length ? f.files[0].name : 'Attach a photo or file'; });
})();
</script>"""
