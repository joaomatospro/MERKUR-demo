"""Agenda: work hours per person, the 40 h week, extra hours, and a month of day tiles."""
from datetime import date, datetime, timedelta
from urllib.parse import quote

from .server import e, page

SCHEMA = """
CREATE TABLE IF NOT EXISTS work_days (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,                 -- 'YYYY-MM-DD' the shift started
    kind        TEXT NOT NULL DEFAULT 'work',  -- work, holiday, sick, public
    start_at    TEXT,                          -- 'HH:MM'
    end_at      TEXT,                          -- 'HH:MM', empty while at work
    break_min   INTEGER NOT NULL DEFAULT 30,
    break_from  TEXT,                          -- 'HH:MM' while on a break
    break_timed INTEGER NOT NULL DEFAULT 0,    -- 1 once the break button was used: break_min is then measured
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, day)
);
CREATE TABLE IF NOT EXISTS work_targets (
    user_id     INTEGER PRIMARY KEY,
    week_hours  REAL NOT NULL DEFAULT 40
);
"""

KINDS = {"work": "Work", "holiday": "Holiday", "sick": "Sick", "public": "Public holiday"}
BREAKS = [(0, "None"), (15, "15 min"), (30, "30 min"), (45, "45 min"), (60, "1 h")]
DEFAULT_BREAK = 30


def init(conn):
    conn.executescript(SCHEMA)


# ---------- numbers ----------

def mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(total):
    total %= 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def fmt(h):
    return f"{h:.1f}".replace(".", ",")


def short(h):
    """Targets read better without a trailing ',0': 40 h, 37,5 h."""
    return fmt(h).replace(",0", "") if fmt(h).endswith(",0") else fmt(h)


def signed(h):
    if round(h, 1) == 0:
        return "±0"
    return ("+" if h > 0 else "−") + fmt(abs(h))


def week_target(conn, uid):
    r = conn.execute("SELECT week_hours FROM work_targets WHERE user_id=?", (uid,)).fetchone()
    return r[0] if r else 40.0


def day_target(week_h):
    return week_h / 5


def is_open(r):
    return r["kind"] == "work" and r["start_at"] and not r["end_at"]


def break_so_far(r, now_m, elapsed):
    """Minutes of break to take off: the measured breaks, or the usual break once the day is long enough to have had one."""
    br = r["break_min"] if r["break_timed"] or elapsed >= 4 * 60 else 0
    if r["break_from"]:
        br += max(0, (now_m - mins(r["break_from"])) % 1440)
    return br


def hours(r, week_h, now=None):
    """Hours a day counts for: worked time after the break; holidays and sick days count as a normal day."""
    if r["kind"] != "work":
        return day_target(week_h)
    if not r["start_at"]:
        return 0.0
    s = mins(r["start_at"])
    if r["end_at"]:
        end = mins(r["end_at"])
        if end <= s:  # worked past midnight
            end += 1440
        return max(0, end - s - r["break_min"]) / 60
    now = now or datetime.now()
    day = date.fromisoformat(r["day"])
    if (now.date() - day).days > 1:
        return 0.0  # never clocked out: counts nothing until the end time is added
    elapsed = (now.hour * 60 + now.minute) - s + 1440 * (now.date() - day).days
    if elapsed < 0:
        return 0.0
    return max(0, elapsed - break_so_far(r, now.hour * 60 + now.minute, elapsed)) / 60


def monday(d):
    return d - timedelta(days=d.weekday())


def all_days(conn, uid):
    return {r["day"]: r for r in conn.execute("SELECT * FROM work_days WHERE user_id=? ORDER BY day", (uid,))}


def week_totals(days, week_h, now):
    """{monday: hours} for every week with at least one entry."""
    out = {}
    for k, r in days.items():
        m = monday(date.fromisoformat(k))
        out[m] = out.get(m, 0.0) + hours(r, week_h, now)
    return out


def balance(weeks, week_h, this_monday):
    """Extra hours over all finished weeks that have entries (an empty week, like a holiday you didn't log, is skipped)."""
    done = sorted(m for m in weeks if m < this_monday)
    run, points = 0.0, [0.0]
    for m in done:
        run += weeks[m] - week_h
        points.append(run)
    return run, points, done


# ---------- pieces ----------

def link(who, month=None, day=None, anchor=""):
    q = f"/agenda?who={who}"
    if month:
        q += f"&m={month}"
    if day:
        q += f"&day={day}"
    return q + anchor


def clock_button(who, action, label, cls=""):
    return (f'<form method="post" action="/agenda/clock"><input type="hidden" name="who" value="{who}">'
            f'<input type="hidden" name="action" value="{action}"><button class="{cls}">{label}</button></form>')


def today_card(conn, who, days, week_h, now):
    today = now.date()
    r = days.get(today.isoformat())
    yesterday = days.get((today - timedelta(days=1)).isoformat())
    if not r and yesterday and is_open(yesterday) and now.hour < 8:
        r = yesterday  # still on last night's shift
    edit = f'<a class="ag-btn ghost" href="{link(who, today.strftime("%Y-%m"), (r["day"] if r else today.isoformat()), "#add")}">Edit times</a>'
    forgot = [k for k, x in days.items() if is_open(x) and k < (today - timedelta(days=1)).isoformat()]
    warn = ""
    if forgot:
        k = forgot[-1]
        d = date.fromisoformat(k)
        warn = (f'<p class="ag-warn">{d.strftime("%a %-d %b")} has no time for leaving work. '
                f'<a href="{link(who, d.strftime("%Y-%m"), k, "#add")}">Add it</a></p>')
    if not r or (r["kind"] == "work" and not r["start_at"]):
        return (f'<div class="card ag-today"><div><p class="ag-lbl">Today</p><div class="ag-big ag-quiet">Not at work</div>'
                f'<p class="sub">Tap when you start and MERKUR keeps the time.</p>{warn}</div>'
                f'<div class="ag-btns">{clock_button(who, "in", "Started work")}'
                f'<a class="ag-btn ghost" href="{link(who, today.strftime("%Y-%m"), today.isoformat(), "#add")}">Day off or other times</a></div></div>')
    if r["kind"] != "work":
        return (f'<div class="card ag-today"><div><p class="ag-lbl">Today</p><div class="ag-big ag-blue">{KINDS[r["kind"]]}</div>'
                f'<p class="sub">Counts as {short(day_target(week_h))} h.</p>{warn}</div><div class="ag-btns">{edit}</div></div>')
    h = hours(r, week_h, now)
    if is_open(r):
        s = mins(r["start_at"])
        br = r["break_min"] if r["break_timed"] else DEFAULT_BREAK
        if r["break_from"]:
            br += max(0, (now.hour * 60 + now.minute - mins(r["break_from"])) % 1440)
        leave = hhmm(s + round(day_target(week_h) * 60) + br)
        state = (f'<span class="ag-live pause">On a break since {r["break_from"]}</span>' if r["break_from"]
                 else '<span class="ag-live">At work</span>')
        brk = clock_button(who, "break", "Back from break" if r["break_from"] else "On a break", "ghost")
        return (f'<div class="card ag-today"><div><p class="ag-lbl">Today {state}</p><div class="ag-big">{fmt(h)} h</div>'
                f'<p class="sub">Started at <b>{r["start_at"]}</b>. Leave at <b>{leave}</b> for a full {short(day_target(week_h))} h day'
                f'{" with a " + str(br) + " min break" if br else ""}.</p>{warn}</div>'
                f'<div class="ag-btns">{clock_button(who, "out", "Left work")}{brk}{edit}</div></div>')
    extra = h - day_target(week_h)
    return (f'<div class="card ag-today"><div><p class="ag-lbl">Today <span class="ag-done">Done</span></p>'
            f'<div class="ag-big">{fmt(h)} h</div>'
            f'<p class="sub">{r["start_at"]} to {r["end_at"]}, {r["break_min"]} min break. '
            f'<b class="{"ag-green" if extra > 0 else "ag-amber" if extra < 0 else ""}">{signed(extra)} h</b> on a {short(day_target(week_h))} h day.</p>{warn}</div>'
            f'<div class="ag-btns">{clock_button(who, "resume", "Back at work", "ghost")}{edit}</div></div>')


def week_card(days, week_h, now):
    today = now.date()
    mon = monday(today)
    per_day, total = [], 0.0
    for i in range(7):
        d = mon + timedelta(days=i)
        r = days.get(d.isoformat())
        h = hours(r, week_h, now) if r else 0.0
        total += h
        per_day.append((d, h, bool(r and is_open(r))))
    pct = min(1.0, total / week_h) if week_h else 1.0
    circ = 251.3
    to_go = week_h - total
    today_r = days.get(today.isoformat())
    left = [d for d, _h, _o in per_day if d.weekday() < 5 and (d > today or (d == today and not (today_r and today_r["end_at"])))]
    if to_go <= 0:
        sub = f'{short(week_h)} h reached. <b class="ag-green">{signed(-to_go)} h</b> extra this week.'
    elif left:
        sub = (f'{fmt(to_go)} h to go in {len(left)} workday{"s" if len(left) != 1 else ""}'
               f'{" including today" if today in left else ""}, about <b>{fmt(to_go / len(left))} h a day</b>.')
    else:
        sub = f'<b class="ag-amber">{fmt(to_go)} h short</b> of {short(week_h)} h this week.'
    bars = ""
    for d, h, open_ in per_day:
        ht = min(100, round(h / 10 * 100))
        bars += (f'<div class="{"on" if d == today else ""}"><i><u class="{"part" if open_ else ""}" style="height:{ht}%"></u></i>'
                 f'{d.strftime("%a")}</div>')
    return (f'<div class="card"><p class="ag-lbl">This week</p><div class="ag-wk">'
            f'<svg class="ag-ring" width="96" height="96" viewBox="0 0 96 96"><circle cx="48" cy="48" r="40" fill="none" stroke="#2c2c2e" stroke-width="9"/>'
            f'<circle cx="48" cy="48" r="40" fill="none" stroke="#3dd68c" stroke-width="9" stroke-linecap="round" stroke-dasharray="{circ * pct:.1f} {circ:.1f}" transform="rotate(-90 48 48)"/>'
            f'<text x="48" y="54" text-anchor="middle" fill="#f2f2f7" font-size="17" font-weight="700">{round(pct * 100)}%</text></svg>'
            f'<div><div class="ag-big ag-mid">{fmt(total)} <span>of {short(week_h)} h</span></div><p class="sub">{sub}</p></div></div>'
            f'<div class="ag-days">{bars}</div></div>')


def spark(points):
    if len(points) < 2:
        return ""
    pts = points[-13:]
    hi, lo = max(pts + [0]), min(pts + [0])
    span = (hi - lo) or 1
    xy = [(2 + i / (len(pts) - 1) * 296, 58 - (v - lo) / span * 52) for i, v in enumerate(pts)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    col = "#3dd68c" if pts[-1] >= 0 else "#ffb224"
    return (f'<svg class="ag-spark" viewBox="0 0 300 64" preserveAspectRatio="none">'
            f'<polygon points="2,62 {line} 298,62" fill="{col}" fill-opacity=".12"/>'
            f'<polyline points="{line}" fill="none" stroke="{col}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>')


def balance_card(weeks, week_h, now):
    run, points, done = balance(weeks, week_h, monday(now.date()))
    if not done:
        return ('<div class="card"><p class="ag-lbl">Extra hours balance</p><div class="ag-big ag-quiet">±0 h</div>'
                f'<p class="sub">Starts counting after the first week with hours in it. Every hour above {short(week_h)} h a week adds up here.</p></div>')
    recent = done[-12:]
    above = sum(1 for m in recent if weeks[m] > week_h)
    last = monday(now.date()) - timedelta(days=7)
    last_txt = (f' Last week: <b class="{"ag-green" if weeks[last] >= week_h else "ag-amber"}">{signed(weeks[last] - week_h)} h</b>.'
                if last in weeks else "")
    return (f'<div class="card"><p class="ag-lbl">Extra hours balance</p>'
            f'<div class="ag-big {"ag-green" if run >= 0 else "ag-amber"}">{signed(run)} h</div>'
            f'<p class="sub">Above {short(week_h)} h in {above} of the last {len(recent)} week{"s" if len(recent) != 1 else ""}.{last_txt}</p>'
            f'{spark(points)}</div>')


def calendar_card(who, days, weeks, week_h, month, now):
    today = now.date()
    first = date(int(month[:4]), int(month[5:]), 1)
    nxt = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    start, end = monday(first), monday(nxt - timedelta(days=1)) + timedelta(days=6)
    head = "".join(f'<div class="ag-dh">{n}</div>' for n in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))
    cells, d, month_total = head + '<div class="ag-dh ag-wcol">Week</div>', start, 0.0
    while d <= end:
        k = d.isoformat()
        r = days.get(k)
        cls = ["ag-t"]
        if d.weekday() >= 5:
            cls.append("we")
        if d.month != first.month:
            cls.append("out")
        if d == today:
            cls.append("today")
        inner = ""
        if r and r["kind"] != "work":
            cls.append("hol")
            inner = f'<div class="h">{KINDS[r["kind"]]}</div><div class="s">counts {short(day_target(week_h))} h</div>'
        elif r and r["start_at"]:
            h = hours(r, week_h, now)
            if d.month == first.month and d <= today:
                month_total += h
            stale = is_open(r) and (today - d).days > 1 or (is_open(r) and (today - d).days == 1 and now.hour >= 8)
            if stale:
                cls.append("miss")
                inner = f'<div class="h">No end</div><div class="s">{r["start_at"]}–?</div>'
            else:
                if h > day_target(week_h) and not is_open(r):
                    cls.append("ot")
                elif h < day_target(week_h) - 1 and not is_open(r):
                    cls.append("short")
                times = f'{r["start_at"]}–{r["end_at"] or "now"}'
                inner = (f'<div class="h">{fmt(h)}<small>h</small></div><div class="s">{times}</div>'
                         f'<span class="fill{" live" if is_open(r) else ""}" style="width:{min(100, round(h / 10 * 100))}%"></span>')
        elif d < today and d.weekday() < 5 and d.month == first.month:
            cls.append("off")
            inner = '<div class="h">Off</div>'
        elif d > today:
            cls.append("fut")
        if r and r["kind"] != "work" and d.month == first.month and d <= today:
            month_total += day_target(week_h)
        cells += f'<a class="{" ".join(cls)}" href="{link(who, month, k, "#add")}"><div class="n">{d.day}</div>{inner}</a>'
        if d.weekday() == 6:
            m = monday(d)
            tot = weeks.get(m)
            label = f'<div class="w">WEEK {m.isocalendar()[1]}</div>'
            if tot is not None:
                if m == monday(today):
                    label += f'<div class="tot">{fmt(tot)} h</div><div class="d ag-quiet">running</div>'
                elif m < monday(today):
                    label += (f'<div class="tot">{fmt(tot)} h</div>'
                              f'<div class="d {"ag-green" if tot >= week_h else "ag-amber"}">{signed(tot - week_h)} h</div>')
            cells += f'<div class="ag-wsum">{label}</div>'
        d += timedelta(days=1)
    name = first.strftime("%B")
    return (f'<div class="card"><p class="ag-lbl"><span><span class="ag-desk">{name} · tap a day to add or fix it</span>'
            f'<span class="ag-phone">{name}</span></span><span class="ag-plain">Month so far <b>{fmt(month_total)} h</b></span></p>'
            f'<div class="ag-cal">{cells}</div>'
            f'<div class="ag-legend"><span><i style="background:#3dd68c"></i>More than {short(day_target(week_h))} h</span>'
            f'<span><i style="background:#ffb224"></i>Short day</span>'
            f'<span><i style="background:#64a8ff"></i>Holiday or sick, counts as {short(day_target(week_h))} h</span>'
            f'<span><i style="box-shadow:inset 0 0 0 1.5px #e5484d"></i>Today</span></div></div>')


def chips(name, options, current):
    return "".join(f'<label class="ag-chip"><input type="radio" name="{name}" value="{v}"{" checked" if str(v) == str(current) else ""}>{e(t)}</label>'
                   for v, t in options)


def form_card(conn, who, days, day, month):
    r = days.get(day)
    d = date.fromisoformat(day)
    brk = r["break_min"] if r else DEFAULT_BREAK
    opts = BREAKS if brk in dict(BREAKS) else sorted(BREAKS + [(brk, f"{brk} min")])
    kind = r["kind"] if r else "work"
    title = "Change " + d.strftime("%A %-d %B") if r else "Add a day"
    delete = ""
    if r:
        delete = (f'<form method="post" action="/agenda/delete" class="ag-del"><input type="hidden" name="who" value="{who}">'
                  f'<input type="hidden" name="id" value="{r["id"]}"><input type="hidden" name="m" value="{month}">'
                  f'<button class="x" onclick="return confirm(\'Delete this day?\')">Delete this day</button></form>')
    return (f'<div class="card" id="add"><p class="ag-lbl">{e(title)}</p>'
            f'<form class="ag-form" method="post" action="/agenda/save"><input type="hidden" name="who" value="{who}">'
            f'<label class="w2">Day<input type="date" name="day" value="{day}" required></label>'
            f'<label>Started<input type="time" name="start" value="{(r["start_at"] or "") if r else ""}"></label>'
            f'<label>Left<input type="time" name="end" value="{(r["end_at"] or "") if r else ""}"></label>'
            f'<div class="w2 ag-f">Break<div class="ag-chips">{chips("break", opts, brk)}</div></div>'
            f'<div class="w2 ag-f">Type<div class="ag-chips">{chips("kind", KINDS.items(), kind)}</div></div>'
            f'<button class="w2">Save</button></form>{delete}</div>')


def recent_card(who, days, week_h, now):
    today = now.date().isoformat()
    rows = [r for k, r in sorted(days.items(), reverse=True) if k <= today][:5]
    if not rows:
        return ""
    out = ""
    for r in rows:
        d = date.fromisoformat(r["day"])
        if r["kind"] != "work":
            sub, val, cls = "counts as a normal day", KINDS[r["kind"]], "ag-blue"
        else:
            h = hours(r, week_h, now)
            sub = f'{r["start_at"]} to {r["end_at"] or "now"}' + (", no break" if not r["break_min"] and r["end_at"] else "")
            val = fmt(h) + " h"
            cls = "" if is_open(r) else "ag-green" if h > day_target(week_h) else "ag-amber" if h < day_target(week_h) - 1 else ""
        out += (f'<a class="ag-li" href="{link(who, d.strftime("%Y-%m"), r["day"], "#add")}"><div>{d.strftime("%a %-d %b")}'
                f'<div class="ag-quiet ag-small">{sub}</div></div><b class="{cls}">{val}</b></a>')
    return f'<div class="card ag-recent"><p class="ag-lbl">Recent days</p><div class="ag-list">{out}</div></div>'


def chart_svg(series, week_h, width, height=290):
    """Bars per week against the minimum line: grey up to the minimum, green above it, amber when short."""
    X0, X1, Y0, Y1 = 46 if width > 600 else 30, width - 10, height - 30, 16
    top = max([week_h + 10] + [t for _m, t, _c in series if t])
    y = lambda v: Y0 - v / top * (Y0 - Y1)
    g = ""
    step = 10 if top <= 60 else 20
    for v in range(0, int(top) + 1, step):
        g += (f'<line x1="{X0}" x2="{X1}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#2c2c2e"/>'
              f'<text x="{X0 - 10}" y="{y(v) + 4:.1f}" fill="#6e6e73" font-size="12" text-anchor="end">{v}</text>')
    bw = (X1 - X0) / len(series)
    for i, (m, tot, cur) in enumerate(series):
        x, w = X0 + i * bw + bw * .2, bw * .6
        if tot:
            base = min(tot, week_h)
            fill = "url(#ag-st)" if cur else "#ffb224" if tot < week_h else "#48484a"
            g += f'<rect x="{x:.1f}" y="{y(base):.1f}" width="{w:.1f}" height="{Y0 - y(base):.1f}" rx="5" fill="{fill}"/>'
            if tot > week_h and not cur:
                g += (f'<rect x="{x:.1f}" y="{y(tot):.1f}" width="{w:.1f}" height="{y(week_h) - y(tot) + 4:.1f}" rx="5" fill="#3dd68c"/>'
                      f'<rect x="{x:.1f}" y="{y(week_h):.1f}" width="{w:.1f}" height="4" fill="#48484a"/>')
            lab, col = (fmt(tot), "#98989d") if cur else (signed(tot - week_h), "#3dd68c" if tot > week_h else "#ffb224" if tot < week_h else "#f2f2f7")
            ly = y(tot if cur else max(tot, week_h)) - 9
            g += f'<text x="{x + w / 2:.1f}" y="{ly:.1f}" fill="{col}" font-size="12.5" font-weight="600" text-anchor="middle">{lab.replace(",0", "")}</text>'
        g += (f'<text x="{x + w / 2:.1f}" y="{Y0 + 20}" fill="{"#e5484d" if cur else "#98989d"}" font-size="12" text-anchor="middle">'
              f'W{m.isocalendar()[1]}</text>')
    g += (f'<line x1="{X0}" x2="{X1}" y1="{y(week_h):.1f}" y2="{y(week_h):.1f}" stroke="#e5484d" stroke-width="1.5" stroke-dasharray="6 5"/>'
          f'<text x="{X1}" y="{y(week_h) - 6:.1f}" fill="#e5484d" font-size="12" text-anchor="end">{short(week_h)} h</text>')
    return (f'<svg viewBox="0 0 {width} {height}" font-family="-apple-system,BlinkMacSystemFont,sans-serif">'
            '<defs><pattern id="ag-st" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            '<rect width="8" height="8" fill="#2c2c2e"/><rect width="4" height="8" fill="#48484a"/></pattern></defs>' + g + '</svg>')


def chart_card(conn, who, days, weeks, week_h, now):
    this_mon = monday(now.date())
    series = [(this_mon - timedelta(weeks=11 - i), weeks.get(this_mon - timedelta(weeks=11 - i)), i == 11) for i in range(12)]
    done = [t for m, t, cur in series if t and not cur]
    start = now.date() - timedelta(weeks=12)
    work = [r for k, r in days.items() if k >= start.isoformat() and r["kind"] == "work" and r["start_at"] and r["end_at"]]
    longest = max(work, key=lambda r: hours(r, week_h), default=None)
    starts = sorted(mins(r["start_at"]) for r in work)
    stats = [
        ("Average week", f"{fmt(sum(done) / len(done))} h" if done else "–", ""),
        (f"Weeks under {short(week_h)} h", str(sum(1 for t in done if t < week_h)), "ag-amber" if any(t < week_h for t in done) else ""),
        ("Longest day", f'{fmt(hours(longest, week_h))} h · {date.fromisoformat(longest["day"]).strftime("%a %-d %b")}' if longest else "–", ""),
        ("Usual start", hhmm(starts[len(starts) // 2]) if starts else "–", ""),
    ]
    dl = "".join(f'<div><dt>{a}</dt><dd class="{c}">{b}</dd></div>' for a, b, c in stats)
    target = (f'<form class="ag-target" method="post" action="/agenda/target"><input type="hidden" name="who" value="{who}">'
              f'<label>Weekly minimum<input name="hours" inputmode="decimal" value="{short(week_h)}"></label>'
              f'<button class="x">Save</button></form>')
    return (f'<section class="card ag-chart"><p class="ag-lbl"><span class="ag-desk">Hours per week · last 12 weeks</span>'
            f'<span class="ag-phone">Hours per week · last 6 weeks</span>'
            f'<span class="ag-plain ag-desk">Dashed line is the {short(week_h)} h minimum</span></p>'
            f'<div class="ag-desk">{chart_svg(series, week_h, 1000)}</div>'
            f'<div class="ag-phone">{chart_svg(series[-6:], week_h, 410)}</div>'
            f'<dl class="ag-stats">{dl}</dl>{target}</section>')


# ---------- page ----------

def people_and_who(conn, q):
    from . import auth
    from .pages import people
    ppl = people(conn)
    ids = [i for i, _n in ppl]
    raw = (q.get("who") or [""])[0]
    me = getattr(auth.CURRENT, "user_id", None)
    who = int(raw) if raw.isdigit() and int(raw) in ids else me if me in ids else (ids[0] if ids else 0)
    return ppl, who


def agenda_page(conn, q, msg="", now=None):
    from .pages import flash
    init(conn)
    now = now or datetime.now()
    today = now.date()
    ppl, who = people_and_who(conn, q)
    month = (q.get("m") or [""])[0]
    try:
        datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        month = today.strftime("%Y-%m")
    day = (q.get("day") or [""])[0]
    try:
        date.fromisoformat(day)
    except ValueError:
        day = today.isoformat() if month == today.strftime("%Y-%m") else month + "-01"
    week_h = week_target(conn, who)
    days = all_days(conn, who)
    weeks = week_totals(days, week_h, now)
    first = date(int(month[:4]), int(month[5:]), 1)
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (first + timedelta(days=32)).strftime("%Y-%m")
    seg = "".join(f'<a class="{"on" if i == who else ""}" href="{link(i, month)}">{e(n)}</a>' for i, n in ppl) if len(ppl) > 1 else ""
    head = (f'<div class="ag-head"><div><p class="ag-eyebrow">{today.strftime("%A, %-d %B")} · Week {today.isocalendar()[1]}</p><h1>Agenda</h1></div>'
            f'<div class="ag-head-r">{f"<nav class=ag-seg>{seg}</nav>" if seg else ""}'
            f'<div class="ag-months"><a href="{link(who, prev_m)}" aria-label="Previous month">‹</a>{first.strftime("%B %Y")}'
            f'<a href="{link(who, next_m)}" aria-label="Next month">›</a></div></div></div>')
    row1 = f'<section class="ag-row1">{today_card(conn, who, days, week_h, now)}{week_card(days, week_h, now)}{balance_card(weeks, week_h, now)}</section>'
    row2 = (f'<section class="ag-row2">{calendar_card(who, days, weeks, week_h, month, now)}'
            f'<div class="ag-side">{form_card(conn, who, days, day, month)}{recent_card(who, days, week_h, now)}</div></section>')
    body = AGENDA_CSS + head + flash(msg) + row1 + row2 + chart_card(conn, who, days, weeks, week_h, now)
    if any(is_open(r) for r in days.values()):
        body += '<script>setTimeout(function(){if(!document.querySelector("#add :focus"))location.reload()},60000)</script>'
    return page("agenda", "Agenda", body)


# ---------- saving ----------

def back(who, msg="", month=None):
    return link(who, month) + ("&msg=" + quote(msg) if msg else "")


def clock(conn, who, action, now=None):
    now = now or datetime.now()
    today = now.date()
    t = now.strftime("%H:%M")
    if action == "in":
        conn.execute("INSERT INTO work_days(user_id, day, kind, start_at, break_min) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(user_id, day) DO UPDATE SET kind='work', start_at=COALESCE(start_at, excluded.start_at)",
                     (who, today.isoformat(), "work", t, DEFAULT_BREAK))
        conn.commit()
        return
    # the open shift: today's, or last night's if it ran past midnight
    r = conn.execute("SELECT * FROM work_days WHERE user_id=? AND day IN (?,?) AND kind='work' AND start_at IS NOT NULL "
                     "ORDER BY (end_at IS NULL) DESC, day DESC LIMIT 1",
                     (who, today.isoformat(), (today - timedelta(days=1)).isoformat())).fetchone()
    if not r:
        return
    if action == "resume":
        conn.execute("UPDATE work_days SET end_at=NULL WHERE id=?", (r["id"],))
    elif action in ("out", "break") and not r["end_at"]:
        if r["break_from"]:  # a break ends when you're back or when you leave
            taken = (mins(t) - mins(r["break_from"])) % 1440
            conn.execute("UPDATE work_days SET break_min=?, break_timed=1, break_from=NULL WHERE id=?",
                         ((r["break_min"] if r["break_timed"] else 0) + taken, r["id"]))
        elif action == "break":
            conn.execute("UPDATE work_days SET break_from=? WHERE id=?", (t, r["id"]))
        if action == "out":
            conn.execute("UPDATE work_days SET end_at=? WHERE id=?", (t, r["id"]))
    conn.commit()


def valid_time(s):
    s = (s or "").strip()
    if not s:
        return None
    return datetime.strptime(s, "%H:%M").strftime("%H:%M")


def save(conn, who, form, now=None):
    now = now or datetime.now()
    try:
        d = date.fromisoformat(form.get("day", ""))
        start, end = valid_time(form.get("start")), valid_time(form.get("end"))
        brk = int(form.get("break") or DEFAULT_BREAK)
        if not 0 <= brk <= 600:
            raise ValueError
    except ValueError:
        return back(who, "Could not read that day or time.")
    kind = form.get("kind") if form.get("kind") in KINDS else "work"
    month = d.strftime("%Y-%m")
    if kind == "work":
        if not start:
            return link(who, month, d.isoformat()) + "&msg=" + quote("Add the time work started.") + "#add"
        if not end and d < now.date() - timedelta(days=1):
            return link(who, month, d.isoformat()) + "&msg=" + quote("Add the time work ended too.") + "#add"
    else:
        start = end = None
    conn.execute("INSERT INTO work_days(user_id, day, kind, start_at, end_at, break_min, break_from, break_timed) VALUES (?,?,?,?,?,?,NULL,0) "
                 "ON CONFLICT(user_id, day) DO UPDATE SET kind=excluded.kind, start_at=excluded.start_at, end_at=excluded.end_at, "
                 "break_min=excluded.break_min, break_from=NULL, break_timed=0",
                 (who, d.isoformat(), kind, start, end, brk))
    conn.commit()
    return back(who, "Saved " + d.strftime("%A %-d %B") + ".", month)


def post(conn, path, form):
    init(conn)
    ppl, who = people_and_who(conn, {"who": [form.get("who", "")]})
    if path == "/agenda/clock":
        clock(conn, who, form.get("action", ""))
        return back(who)
    if path == "/agenda/save":
        return save(conn, who, form)
    if path == "/agenda/delete" and form.get("id", "").isdigit():
        conn.execute("DELETE FROM work_days WHERE id=? AND user_id=?", (int(form["id"]), who))
        conn.commit()
        return back(who, "Day deleted.", form.get("m") or None)
    if path == "/agenda/target":
        try:
            h = float((form.get("hours") or "").replace(",", "."))
            if not 1 <= h <= 100:
                raise ValueError
        except ValueError:
            return back(who, "The weekly minimum should be a number of hours.")
        conn.execute("INSERT INTO work_targets(user_id, week_hours) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET week_hours=excluded.week_hours",
                     (who, h))
        conn.commit()
        return back(who, f"Weekly minimum set to {fmt(h).replace(',0', '')} h.")
    return None


AGENDA_CSS = """<style>
.ag-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
.ag-eyebrow{color:var(--red);font-size:13px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;margin:0 0 4px}
.ag-head h1{font-size:34px;letter-spacing:-.025em}
.ag-head-r{display:flex;gap:12px;align-items:center}
.ag-seg{display:flex;background:var(--card);border-radius:10px;padding:3px}
.ag-seg a{padding:6px 16px;border-radius:8px;font-size:14px;color:var(--quiet);text-decoration:none}
.ag-seg a.on{background:#3a3a3c;color:var(--ink);font-weight:600}
.ag-months{display:flex;align-items:center;gap:4px;font-weight:600;font-size:15px;white-space:nowrap}
.ag-months a{color:var(--red);font-size:22px;padding:0 8px;text-decoration:none}
.ag-lbl{font-size:13px;color:var(--quiet);letter-spacing:.04em;text-transform:uppercase;margin:0 0 10px;display:flex;justify-content:space-between;align-items:center;gap:10px}
.ag-plain{text-transform:none;letter-spacing:0}.ag-plain b{color:var(--ink);margin-left:4px}
.ag-row1{display:grid;grid-template-columns:1.25fr 1fr 1fr;gap:14px}
.ag-big{font-size:46px;font-weight:700;letter-spacing:-.035em;line-height:1.05}
.ag-big.ag-mid{font-size:38px}.ag-big span{font-size:20px;font-weight:600;color:var(--quiet);letter-spacing:-.01em}
.ag-green{color:var(--accent)}.ag-amber{color:var(--bad)}.ag-quiet{color:var(--quiet)}.ag-blue{color:#64a8ff}.ag-small{font-size:13px}
.card .sub b{color:var(--ink)}.card .sub b.ag-green{color:var(--accent)}.card .sub b.ag-amber{color:var(--bad)}
.ag-today{display:flex;flex-direction:column;justify-content:space-between;gap:14px}
.ag-live{display:inline-flex;align-items:center;gap:8px;color:var(--accent);font-weight:600}
.ag-live::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 4px rgba(61,214,140,.16)}
.ag-live.pause{color:var(--bad)}.ag-live.pause::before{background:var(--bad);box-shadow:0 0 0 4px rgba(255,178,36,.16)}
.ag-done{color:var(--quiet);font-weight:600}
.ag-warn{margin:10px 0 0;font-size:14px;color:var(--bad)}.ag-warn a{color:var(--ink)}
.ag-btns{display:flex;gap:10px;flex-wrap:wrap}
.ag-btns form{margin:0}
.ag-btns button,.ag-btn{width:auto;line-height:1.25;border:0;border-radius:11px;padding:11px 18px;font-weight:600;font-size:15px;text-decoration:none;display:inline-block}
.ag-btns button.ghost,.ag-btn.ghost{background:#2c2c2e;color:var(--ink)}
.ag-wk{display:flex;gap:18px;align-items:center}.ag-ring{flex:none}
.ag-days{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin-top:14px}
.ag-days div{text-align:center;font-size:11px;color:var(--quiet)}
.ag-days div.on{color:var(--ink);font-weight:600}
.ag-days i{display:block;height:34px;border-radius:5px;background:#2c2c2e;position:relative;overflow:hidden;margin-bottom:4px}
.ag-days u{position:absolute;left:0;right:0;bottom:0;background:var(--accent);border-radius:5px}
.ag-days u.part{background:repeating-linear-gradient(135deg,var(--accent) 0 4px,rgba(61,214,140,.45) 4px 8px)}
.ag-spark{margin-top:12px;width:100%;height:64px;display:block}
.ag-row2{display:grid;grid-template-columns:minmax(0,2fr) minmax(320px,1fr);gap:14px;align-items:start}
.ag-cal{display:grid;grid-template-columns:repeat(7,minmax(0,1fr)) 92px;gap:6px}
.ag-dh{font-size:12px;color:var(--quiet);padding:0 4px 2px;letter-spacing:.04em;text-transform:uppercase}
.ag-t{background:#242426;border-radius:11px;min-height:96px;padding:9px 10px;display:flex;flex-direction:column;justify-content:space-between;position:relative;overflow:hidden;text-decoration:none;color:var(--ink)}
.ag-t:hover{box-shadow:inset 0 0 0 1px #48484a}
.ag-t .n{font-size:13px;color:var(--quiet);font-weight:600}
.ag-t .h{font-size:22px;font-weight:700;letter-spacing:-.03em}
.ag-t .h small{font-size:13px;font-weight:500;color:var(--quiet);margin-left:2px}
.ag-t .s{font-size:11.5px;color:var(--quiet);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ag-t .fill{position:absolute;left:0;bottom:0;height:3px;background:var(--accent)}
.ag-t .fill.live{background:repeating-linear-gradient(90deg,var(--accent) 0 6px,transparent 6px 10px)}
.ag-t.ot .h{color:var(--accent)}
.ag-t.short .fill{background:var(--bad)}
.ag-t.miss .h{color:var(--bad);font-size:15px}
.ag-t.we{background:#141416}
.ag-t.out{background:transparent;border:1px dashed #2c2c2e}.ag-t.out .n{color:#48484a}
.ag-t.off .h{color:#48484a;font-size:15px;font-weight:500}
.ag-t.hol{background:rgba(10,132,255,.10)}.ag-t.hol .h{color:#64a8ff;font-size:15px;font-weight:600}
.ag-t.today{box-shadow:inset 0 0 0 1.5px var(--red)}.ag-t.today .n{color:var(--red)}
.ag-t.fut .n{color:#48484a}
.ag-wsum{padding:9px 10px;display:flex;flex-direction:column;justify-content:center;gap:2px;border-left:1px solid var(--line)}
.ag-wsum .w{font-size:11px;color:var(--quiet);letter-spacing:.04em}
.ag-wsum .tot{font-size:18px;font-weight:700;letter-spacing:-.02em}
.ag-wsum .d{font-size:12.5px;font-weight:600}
.ag-legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;color:var(--quiet);margin-top:14px}
.ag-legend span{display:inline-flex;align-items:center;gap:6px}
.ag-legend i{width:10px;height:10px;border-radius:3px;display:inline-block}
.ag-side{display:flex;flex-direction:column;gap:14px;min-width:0}
.ag-form{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.ag-form label,.ag-f{display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--quiet)}
.ag-form .w2{grid-column:1/-1}
.ag-form input[type=date],.ag-form input[type=time]{background:#2c2c2e;border-color:#2c2c2e;width:100%}
.ag-chips{display:flex;gap:6px;flex-wrap:wrap}
.ag-chip{background:#2c2c2e;border-radius:20px;padding:6px 12px;font-size:13px;color:var(--quiet);cursor:pointer}
.ag-chip input{position:absolute;opacity:0;pointer-events:none}
.ag-chip:has(input:checked){background:var(--red-soft);color:var(--ink);box-shadow:inset 0 0 0 1px var(--red)}
.ag-del{margin-top:10px;display:flex;justify-content:flex-end}
.ag-list{display:flex;flex-direction:column}
.ag-li{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-top:1px solid var(--line);font-size:15px;text-decoration:none;color:var(--ink)}
.ag-li:first-child{border-top:0;padding-top:2px}
.ag-chart svg{width:100%;height:auto;display:block}
.ag-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:16px 0 0;border-top:1px solid var(--line);padding-top:14px}
.ag-stats dt{font-size:12px;color:var(--quiet)}.ag-stats dd{margin:2px 0 0;font-weight:600;font-size:17px}
.ag-target{display:flex;align-items:flex-end;gap:8px;margin-top:14px}
.ag-target label{display:flex;flex-direction:column;gap:5px;font-size:12.5px;color:var(--quiet)}
.ag-target input{width:90px}
.ag-phone{display:none}
@media (max-width:1100px){.ag-row1{grid-template-columns:1fr 1fr}.ag-row1>.ag-today{grid-column:1/-1}.ag-row2{grid-template-columns:1fr}}
@media (max-width:720px){
  .ag-head{flex-direction:column;align-items:flex-start}.ag-head h1{font-size:30px}
  .ag-head-r{width:100%;justify-content:space-between}
  .ag-row1{grid-template-columns:1fr}
  .ag-big{font-size:40px}
  .ag-cal{grid-template-columns:repeat(7,minmax(0,1fr));gap:4px}
  .ag-wsum,.ag-wcol{display:none}
  .ag-t{min-height:58px;padding:6px;border-radius:8px}
  .ag-t .s{display:none}.ag-t .n{font-size:11px}
  .ag-t .h{font-size:14px}.ag-t .h small{display:none}
  .ag-t.off .h,.ag-t.hol .h,.ag-t.miss .h{font-size:10px}
  .ag-dh{font-size:10px;text-align:center;padding:0}
  .ag-stats{grid-template-columns:1fr 1fr}
  .ag-desk{display:none}.ag-phone{display:block}
  .ag-lbl .ag-phone{display:inline}
}
</style>"""
