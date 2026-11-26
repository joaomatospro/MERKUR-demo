"""Two-way sync between MERKUR and the Obsidian vault (a MERKUR/ folder inside it).

MERKUR -> Obsidian: projects, to-dos, agenda (work days, holidays, birthdays), groceries, wishlist,
gear lists, books and kitchen recipes are written as Markdown notes.
Obsidian -> MERKUR: ticking or unticking a box changes the item in MERKUR, and a new "- [ ] ..." line
in To Do or Groceries becomes a new item. Everything else in these notes is rewritten on every sync,
so other edits there are lost (make them in MERKUR).

Each checkbox line ends with a hidden Obsidian comment like %%m78%% (the MERKUR item id).
A state file (data/obsidian-sync.json) remembers what the last sync wrote, so a changed box is told
apart from a change made in MERKUR. If both sides changed the same item, MERKUR wins.

Run:  python3 -m merkur.obsidian            (one sync)
      python3 -m merkur.obsidian --dry-run  (show what would change, write nothing)
"""
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store as S
from .db import DATA_DIR, connect

VAULT = Path(os.environ.get("MERKUR_VAULT", Path.home() / "Documents/Obsidian Vault"))
FOLDER = "MERKUR"
STATE = DATA_DIR / "obsidian-sync.json"
LOG = DATA_DIR / "obsidian-sync.log"

HEAD_2WAY = "> [!info] Synced with MERKUR every hour. Tick or untick boxes here and MERKUR follows.{extra}\n> Other edits in this note are replaced on the next sync.\n"
HEAD_RO = "> [!info] Copied from MERKUR every hour. Read only: edits here are replaced on the next sync.\n"
LINE = re.compile(r"^\s*[-*] \[([ xX])\]\s?(.*?)\s*(?:%%m(\d+)%%)?\s*$")
GEAR_NOTES = {"mountaineering": "Mountaineering Gear", "camping": "Camping Gear", "snow": "Snow Gear", "gear": "EDC", "books": "Books"}
KITCHEN = {"recipes": "Recipes", "desserts": "Desserts", "cocktails": "Cocktails"}
VAULT_PROJECTS = {"vespa": "Projects/Vespa/Vespa"}  # project name word -> an existing vault note to link


# ---------- small helpers ----------

def data_of(it):
    return {k: v for k, v in it.items() if k not in ("id", "kind", "created_at", "updated_at")}


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", str(s or "Untitled"))
    return re.sub(r"\s+", " ", s).strip()[:80] or "Untitled"


def one_line(s):
    return re.sub(r"\s+", " ", str(s or "")).replace("%%", "%").strip()


def eur(v):
    return f"€{v:,.2f}".replace(",", " ").replace(".00", "") if isinstance(v, (int, float)) else ""


def check_line(checked, text, item_id):
    return f"- [{'x' if checked else ' '}] {text} %%m{item_id}%%"


def fdate(d):
    try:
        return datetime.strptime(d, "%Y-%m-%d").strftime("%d %b %Y")
    except (TypeError, ValueError):
        return ""


def app_url():
    try:
        from . import tls
        name = tls.tailscale_name()
    except Exception:
        name = None
    port = os.environ.get("MERKUR_PORT", "8765")
    return f"https://{name}:{port}" if name else f"http://localhost:{port}"


# ---------- what each box means ----------
# kind -> (is the box ticked for this item?, set the item to ticked/unticked)

def _is_have(it):
    return it.get("status") == "have"


def _is_bought_wish(it):
    return it.get("status") == "bought"


CHECKS = {
    "todo": (lambda it: bool(it.get("done")), lambda d, v: dict(d, done=v)),
    "groceries": (lambda it: bool(it.get("bought")), lambda d, v: dict(d, bought=v)),
    "wishlist": (_is_bought_wish, lambda d, v: dict(d, status="bought" if v else "wanted")),
}
for _k in GEAR_NOTES:
    CHECKS[_k] = (_is_have, lambda d, v: dict(d, status="have" if v else "want"))


FIELD = {"todo": "done", "groceries": "bought"}  # the stored field behind a box; every other kind uses "status"


def field_value(it):
    return it.get(FIELD.get(it["kind"], "status"))


def apply_check(conn, it, value):
    """Tick/untick from Obsidian. Same effect as the app's buttons, but nothing is added to Budget."""
    kind = it["kind"]
    d = CHECKS[kind][1](data_of(it), value)
    S.update(conn, it["id"], d)
    if value and kind == "wishlist":  # a wish that came from a gear list moves to Have there
        src_kind, _, sid = str(it.get("source") or "").partition(":")
        src = S.get(conn, int(sid)) if sid.isdigit() else None
        if src and src["kind"] == src_kind and src_kind in S.BELONGING_KINDS:
            S.update(conn, src["id"], dict(data_of(src), status="have"))
    if value and kind in S.BELONGING_KINDS and it.get("wish_id"):
        w = S.get(conn, it["wish_id"])
        if w and w["kind"] == "wishlist":
            S.update(conn, w["id"], dict(data_of(w), status="bought"))


# ---------- notes MERKUR writes ----------

def note_todo(conn):
    items = S.list_kind(conn, "todo")
    order = {"high": 0, "normal": 1, "low": 2}
    items.sort(key=lambda it: (bool(it.get("done")), order.get(it.get("priority"), 1), it.get("due") or "9999", it["id"]))
    lines = ["# To Do", "", HEAD_2WAY.format(extra=" New lines like \"- [ ] Call the garage\" become new tasks."), ""]
    open_, done = [it for it in items if not it.get("done")], [it for it in items if it.get("done")]
    lines.append("## Open")
    for it in open_:
        bits = [one_line(it.get("title"))]
        if it.get("priority") == "high":
            bits.append("**high**")
        if it.get("due"):
            bits.append(f"due {fdate(it['due'])}")
        area = re.sub(r"[^\w-]", "", str(it.get("area") or "").lower())
        if area:
            bits.append("#" + area)
        lines.append(check_line(False, " · ".join(b for b in bits if b), it["id"]))
    lines += ["", "## Done"] + [check_line(True, one_line(it.get("title")), it["id"]) for it in done]
    return "\n".join(lines) + "\n", items


def note_groceries(conn):
    items = S.list_kind(conn, "groceries")
    lines = ["# Groceries", "", HEAD_2WAY.format(extra=" New lines like \"- [ ] Milk\" become new items (put them under a heading to pick the category)."), ""]
    for cat in S.GROCERY_CATEGORIES:
        mine = sorted([it for it in items if (it.get("category") or "other") == cat and not it.get("bought")], key=lambda it: str(it.get("name")).lower())
        if mine:
            lines.append(f"## {cat[0].upper() + cat[1:]}")
            for it in mine:
                extra = " · ".join(x for x in (one_line(it.get("qty")), one_line(it.get("note"))) if x)
                lines.append(check_line(False, one_line(it.get("name")) + (f" ({extra})" if extra else ""), it["id"]))
            lines.append("")
    got = [it for it in items if it.get("bought")]
    lines.append("## In the basket")
    lines += [check_line(True, one_line(it.get("name")), it["id"]) for it in got]
    return "\n".join(lines) + "\n", items


def who_label(it):
    return it.get("who") or "Shared"


def note_wishlist(conn):
    items = [it for it in S.list_kind(conn, "wishlist") if it.get("status") != "dropped"]
    items.sort(key=lambda it: (-(it.get("desire") or 0), str(it.get("name")).lower()))
    lines = ["# Wishlist", "", HEAD_2WAY.format(extra=" Ticking marks a wish as bought (nothing is added to Budget)."), ""]
    for who in sorted({who_label(it) for it in items}, key=lambda w: (w != "Shared", w)):
        lines.append(f"## {who}")
        for it in [it for it in items if who_label(it) == who]:
            bits = [f"[{one_line(it.get('name'))}]({it['url']})" if it.get("url") else one_line(it.get("name"))]
            bits += [x for x in (eur(it.get("price")), one_line(it.get("store")),
                                 f"want {it['desire']}/10" if it.get("desire") else "",
                                 "waiting for sale" if it.get("status") == "waiting for sale" else "") if x]
            lines.append(check_line(_is_bought_wish(it), " · ".join(bits), it["id"]))
        lines.append("")
    return "\n".join(lines), items


def note_gear(conn, kind):
    items = S.list_kind(conn, kind)
    title = GEAR_NOTES[kind]
    lines = [f"# {title}", "", HEAD_2WAY.format(extra=" Ticked = have, unticked = want to buy."), ""]
    groups = {}
    for it in items:
        key = (it.get("kit") or "EDC") if kind == "gear" else (it.get("category") or "Other")
        groups.setdefault(str(key), []).append(it)
    for key in sorted(groups, key=str.lower):
        lines.append(f"## {key}")
        for it in sorted(groups[key], key=lambda it: (_is_have(it), str(it.get("name")).lower())):
            bits = [one_line(it.get("name"))]
            if kind == "books" and it.get("author"):
                bits[0] += f" by {one_line(it['author'])}"
            bits += [x for x in (one_line(it.get("brand")), f"x{it['qty']}" if (it.get("qty") or 1) > 1 else "",
                                 eur(it.get("price")), f"{it['weight']} g" if it.get("weight") else "",
                                 one_line(it.get("who"))) if x]
            lines.append(check_line(_is_have(it), " · ".join(bits), it["id"]))
        lines.append("")
    return "\n".join(lines), items


def note_project(it, base):
    d = it
    lines = ["---", "type: merkur-project", f"status: {d.get('status') or 'idea'}", f"merkur_id: {it['id']}", "---",
             f"# {one_line(d.get('name'))}", "", HEAD_RO]
    facts = [("Status", d.get("status")), ("Type", d.get("category")), ("Priority", d.get("priority")),
             ("Start", fdate(d.get("start"))), ("Target", fdate(d.get("deadline"))),
             ("Budget", eur(d.get("budget"))), ("Spent", eur(d.get("spent"))), ("Next step", one_line(d.get("next")))]
    facts = [(k, v) for k, v in facts if v]
    if facts:
        lines += ["| | |", "|---|---|"] + [f"| {k} | {str(v).replace('|', '/')} |" for k, v in facts] + [""]
    name = str(d.get("name") or "").lower()
    for key, path in VAULT_PROJECTS.items():
        if key in name.replace(" ", "") or key in name.split():
            lines += [f"Vault note: [[{path}|{path.rsplit('/', 1)[-1]}]]", ""]
    if d.get("description"):
        lines += ["## Description", str(d["description"]).strip(), ""]
    has_list = any(isinstance(p, dict) and p.get("name") for p in d.get("items") or [])
    for field, head in ((("tools", "Tools"),) if has_list else (("parts", "Parts and materials"), ("tools", "Tools"))):
        rows = [one_line(l) for l in str(d.get(field) or "").splitlines() if l.strip()]
        if rows:
            lines += [f"## {head}"] + [f"- {r}" for r in rows] + [""]
    parts = [p for p in d.get("items") or [] if isinstance(p, dict) and p.get("name")]
    if parts:
        total = {"bought": 0.0, "planned": 0.0}
        lines.append("## Parts list")
        groups = {}
        for p in parts:
            groups.setdefault(p.get("group") or "Parts", []).append(p)
        for g, rows in groups.items():
            lines += [f"### {one_line(g)}", "| Part | Ref | Price | Status |", "|---|---|---|---|"]
            for p in rows:
                name = one_line(p["name"]).replace("|", "/")
                name = f"[{name}]({p['url']})" if p.get("url") else name
                try:
                    price = float(p.get("price") or 0)
                except (TypeError, ValueError):
                    price = 0.0
                st = p.get("status") or "bought"
                total["bought" if st == "bought" else "planned"] += price
                try:
                    q = int(p.get("qty") or 1)
                except (TypeError, ValueError):
                    q = 1
                qty = f" x{q}" if q > 1 else ""
                lines.append(f"| {name}{qty} | {one_line(p.get('ref')).replace('|', '/')} | {eur(price) if price else ''} | {st} |")
            lines.append("")
        lines += [f"Bought **{eur(total['bought']) or '€0'}**" + (f" · Planned **{eur(total['planned'])}**" if total["planned"] else ""), ""]
    links = [l.strip() for l in str(d.get("links") or "").splitlines() if l.strip()]
    if links:
        lines += ["## Links"] + [f"- {l}" for l in links] + [""]
    if d.get("notes"):
        lines += ["## Notes and progress", str(d["notes"]).strip(), ""]
    lines.append(f"[Open in MERKUR]({base}/projects/{it['id']})")
    return "\n".join(lines).replace("\r", "") + "\n"


def note_kitchen(it, base, connections=None):
    kind = it["kind"]
    lines = ["---", f"type: merkur-{S.KINDS[kind]['one']}", f"merkur_id: {it['id']}"]
    if it.get("tags"):
        lines.append("tags: [" + ", ".join(re.sub(r"[^\w-]", "-", t.lower()) for t in S.split_tags(it["tags"])) + "]")
    lines += ["---", f"# {one_line(it.get('title'))}", "", HEAD_RO]
    facts = [x for x in (f"{it['servings']} servings" if it.get("servings") else "", f"{it['minutes']} min" if it.get("minutes") else "",
                         one_line(it.get("cuisine")), one_line(it.get("spirit")), f"Glass: {one_line(it['glass'])}" if it.get("glass") else "",
                         f"Garnish: {one_line(it['garnish'])}" if it.get("garnish") else "", f"Oven: {one_line(it['oven'])}" if it.get("oven") else "") if x]
    if facts:
        lines += [" · ".join(facts), ""]
    ing = [one_line(l) for l in str(it.get("ingredients") or "").splitlines() if l.strip()]
    if ing:
        lines += ["## Ingredients"] + [f"- {l}" for l in ing] + [""]
    steps = [one_line(l) for l in str(it.get("steps") or "").splitlines() if l.strip()]
    infos = it.get("step_info") or []
    if steps:
        lines.append("## Method" if kind == "cocktails" else "## Steps")
        for i, s in enumerate(steps):
            lines.append(f"{i + 1}. {s}")
            if i < len(infos) and infos[i]:
                lines.append(f"   *{one_line(infos[i])}*")
        lines.append("")
    if it.get("source"):
        lines += [f"Source: {it['source']}", ""]
    if connections:
        lines += ["## Connections"] + connections + [""]
    lines.append(f"[Open in MERKUR]({base}/{kind}/{it['id']})")
    return "\n".join(lines).replace("\r", "") + "\n"


def link(rel, text=None):
    path = rel[:-3] if rel.endswith(".md") else rel
    return f"[[{path}|{text or path.rsplit('/', 1)[-1]}]]"


def build_kitchen(conn, base):
    """Recipe, dessert and cocktail notes, linked together: every cocktail links its bottles and mixers
    (one note each, under Kitchen/Bar, listing the cocktails that use it), cocktails that share two or more
    of them, and the Kitchen hub."""
    from . import bar as BAR
    hub = f"{FOLDER}/Kitchen/Kitchen.md"
    have = {k for k, (h, _c) in BAR.bar_rows(conn).items() if h}
    notes, paths, uses = {}, {}, {}
    for kind, folder in KITCHEN.items():
        for it in S.list_kind(conn, kind):
            rel = f"{FOLDER}/Kitchen/{folder}/{safe_name(it.get('title'))}.md"
            if rel in paths.values():
                rel = rel[:-3] + f" ({it['id']}).md"
            paths[it["id"]] = rel
            if kind == "cocktails":
                keys = BAR.needs(it.get("ingredients"))
                sp = str(it.get("spirit") or "")
                if sp and sp not in ("none", "other") and sp not in keys:
                    keys.insert(0, sp)
                uses[it["id"]] = keys
    bar_rel = {k: f"{FOLDER}/Kitchen/Bar/{safe_name(BAR.label(k))}.md" for ks in uses.values() for k in ks}
    items = {it["id"]: it for kind in KITCHEN for it in S.list_kind(conn, kind)}

    def can_make(cid):
        return all(BAR.has(k, have) for k in uses[cid])

    for iid, it in items.items():
        conn_lines = [f"- Part of {link(hub, 'Kitchen')}"]
        if it["kind"] == "cocktails":
            keys = uses[iid]
            if keys:
                conn_lines.append("- Uses: " + " · ".join(link(bar_rel[k], BAR.label(k)) + ("" if not have or BAR.has(k, have) else " (not in your bar)") for k in keys))
            sp = str(it.get("spirit") or "")
            if sp in bar_rel:
                conn_lines.append(f"- Base spirit: {link(bar_rel[sp], BAR.label(sp))}")
            sim = sorted(((len(set(keys) & set(uses[o])), items[o].get("title") or "", o) for o in uses if o != iid), key=lambda x: (-x[0], x[1]))
            sim = [x for x in sim if x[0] >= 2][:6]
            if sim:
                conn_lines.append("- Similar (shares 2+ ingredients): " + " · ".join(link(paths[o], t) for _n, t, o in sim))
            if have:
                conn_lines.append("- " + ("You can make this with what's in your bar." if can_make(iid) else "Missing something from your bar."))
        notes[paths[iid]] = (note_kitchen(it, base, conn_lines), None, [])

    # one note per bottle / mixer
    for k, rel in bar_rel.items():
        users_ = sorted((items[c].get("title") or "", c) for c, ks in uses.items() if k in ks)
        lines = ["---", "type: merkur-bar", f"shelf: {BAR.SHELF.get(k, 'Other')}", f"in_bar: {'true' if BAR.has(k, have) else 'false'}", "---",
                 f"# {BAR.label(k)}", "", HEAD_RO,
                 BAR.SHELF.get(k, "Other") + ((" · In your bar" if BAR.has(k, have) else " · Not in your bar") if have else ""), "",
                 f"## Cocktails with {BAR.label(k).lower()} ({len(users_)})"]
        lines += [f"- {link(paths[c], t)}" for t, c in users_] + ["", f"Part of {link(hub, 'Kitchen')}"]
        notes[rel] = ("\n".join(lines) + "\n", None, [])

    # the hub
    lines = ["# Kitchen", "", HEAD_RO]
    for kind, folder in KITCHEN.items():
        mine = sorted((it.get("title") or "", iid) for iid, it in items.items() if it["kind"] == kind)
        if not mine:
            continue
        lines.append(f"## {folder} ({len(mine)})")
        if kind == "cocktails":
            ok = [(t, c) for t, c in mine if can_make(c)]
            lines += [f"### You can make now ({len(ok)})", (" · ".join(link(paths[c], t) for t, c in ok) or "None yet with what's in your bar.") if have else "Tick the bottles you have in MERKUR (Cocktails > My bar) to see this.", ""]
            by_sp = {}
            for t, c in mine:
                by_sp.setdefault(str(items[c].get("spirit") or "other"), []).append((t, c))
            for sp in sorted(by_sp):
                head = link(bar_rel[sp], BAR.label(sp)) if sp in bar_rel else BAR.label(sp)
                lines.append(f"### {head}")
                lines += [f"- {link(paths[c], t)}" for t, c in by_sp[sp]]
                lines.append("")
            shelves = {}
            for k, rel in bar_rel.items():
                shelves.setdefault(BAR.SHELF.get(k, "Other"), []).append((BAR.label(k), rel, BAR.has(k, have)))
            lines.append("## Bar")
            for sh in sorted(shelves):
                lines.append(f"- {sh}: " + " · ".join(link(r, n) + ("" if h or not have else " (no)") for n, r, h in sorted(shelves[sh])))
            lines.append("")
        else:
            lines += [f"- {link(paths[c], t)}" for t, c in mine] + [""]
    lines.append(f"Back to {link(f'{FOLDER}/MERKUR.md', 'MERKUR')}")
    notes[hub] = ("\n".join(lines) + "\n", None, [])
    return notes


def note_agenda_month(conn, month, users):
    rows = conn.execute("SELECT w.*, u.username FROM work_days w JOIN users u ON u.id=w.user_id "
                        "WHERE substr(w.day,1,7)=? ORDER BY w.day, u.username", (month,)).fetchall()
    label = datetime.strptime(month + "-01", "%Y-%m-%d").strftime("%B %Y")
    lines = ["---", "type: merkur-agenda", f"month: {month}", "---", f"# Agenda {label}", "", HEAD_RO]
    for user in users:
        mine = [r for r in rows if r["username"] == user]
        if not mine:
            continue
        lines += [f"## {user}", "| Day | What | Hours | Note |", "|---|---|---|---|"]
        for r in mine:
            d = datetime.strptime(r["day"], "%Y-%m-%d")
            what = {"work": "Work", "holiday": "Holiday", "sick": "Sick", "public": "Public holiday"}.get(r["kind"], r["kind"])
            hrs = f"{r['start_at'] or ''}–{r['end_at'] or '…'}" if r["kind"] == "work" and r["start_at"] else ""
            lines.append(f"| {d:%a %d} | {what} | {hrs} | {one_line(r['note']).replace('|', '/')} |")
        lines.append("")
    return "\n".join(lines)


def note_agenda_home(conn, users, months):
    today = date.today()
    upcoming = conn.execute("SELECT w.*, u.username FROM work_days w JOIN users u ON u.id=w.user_id "
                            "WHERE w.day>=? AND w.day<=? ORDER BY w.day, u.username",
                            (today.isoformat(), (today + timedelta(days=14)).isoformat())).fetchall()
    lines = ["# Agenda", "", HEAD_RO, "## Next 14 days"]
    if upcoming:
        lines += ["| Day | Who | What |", "|---|---|---|"]
        for r in upcoming:
            what = "Holiday" if r["kind"] == "holiday" else ("Public holiday" if r["kind"] == "public" else ("Sick" if r["kind"] == "sick" else
                   f"Work {r['start_at'] or ''}–{r['end_at'] or ''}".strip("– ")))
            lines.append(f"| {datetime.strptime(r['day'], '%Y-%m-%d'):%a %d %b} | {r['username']} | {what} |")
    else:
        lines.append("Nothing logged yet.")
    lines += ["", "## Birthdays"]
    for r in conn.execute("SELECT u.username, p.birthday FROM profile p JOIN users u ON u.id=p.user_id WHERE p.birthday != '' ORDER BY u.username"):
        try:
            b = datetime.strptime(r["birthday"], "%Y-%m-%d").date()
        except ValueError:
            continue
        nxt = b.replace(year=today.year)
        if nxt < today:
            nxt = nxt.replace(year=today.year + 1)
        lines.append(f"- {r['username']}: {b:%d %B} (turns {nxt.year - b.year} on {nxt:%a %d %b %Y}, in {(nxt - today).days} days)")
    lines += ["", "## Holidays this year"]
    hol = conn.execute("SELECT w.day, u.username, w.kind FROM work_days w JOIN users u ON u.id=w.user_id "
                       "WHERE w.kind IN ('holiday','public') AND substr(w.day,1,4)=? ORDER BY w.day", (str(today.year),)).fetchall()
    for user in users:
        days = [r["day"] for r in hol if r["username"] == user and r["kind"] == "holiday"]
        if days:
            lines.append(f"- {user}: {len(days)} days ({fdate(days[0])} to {fdate(days[-1])})")
    lines += ["", "## Months"] + [f"- [[MERKUR/Agenda/{m}|{datetime.strptime(m + '-01', '%Y-%m-%d'):%B %Y}]]" for m in sorted(months, reverse=True)]
    return "\n".join(lines) + "\n"


def note_index(base):
    return "\n".join([
        "# MERKUR", "", "> [!home] Your MERKUR data, synced every hour.",
        "> Tick boxes in To Do, Groceries, Wishlist and the gear lists, and MERKUR follows. The rest is read only.", "",
        "## Lists", "- [[MERKUR/To Do|To Do]]", "- [[MERKUR/Groceries|Groceries]]", "- [[MERKUR/Wishlist|Wishlist]]",
        "- Gear: " + ", ".join(f"[[MERKUR/Gear/{n}|{n}]]" for k, n in GEAR_NOTES.items() if k != "books"),
        "- [[MERKUR/Gear/Books|Books]]", "",
        "## Projects", "```dataview", 'TABLE status FROM "MERKUR/Projects" WHERE type = "merkur-project" SORT status', "```", "",
        "## Agenda", "- [[MERKUR/Agenda/Agenda|Agenda]] (next 14 days, birthdays, holidays, months)", "",
        "## Kitchen", "- [[MERKUR/Kitchen/Kitchen|Kitchen]] (recipes, desserts, cocktails and your bar, all linked)", "",
        f"[Open MERKUR]({base})", ""])


# ---------- sync ----------

def sha(text):
    return hashlib.sha1(text.encode()).hexdigest()


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"notes": {}}


def read_back(conn, rel, kind, state, log, dry):
    """Apply box changes (and new lines, for To Do and Groceries) made in Obsidian to one note."""
    path = VAULT / rel
    if not path.exists():
        return
    if (path.parent / f".{path.name}.icloud").exists():
        log.append(f"skip {rel}: still downloading from iCloud")
        return
    text = path.read_text()
    old = state["notes"].get(rel)
    if old and old.get("sha") == sha(text):
        return  # untouched since the last sync
    prev = (old or {}).get("checks", {})
    section = ""
    for raw in text.splitlines():
        h = re.match(r"^##\s+(.*)$", raw)
        if h:
            section = h.group(1).strip().lower()
            continue
        m = LINE.match(raw)
        if not m:
            continue
        ticked, body, iid = m.group(1).lower() == "x", m.group(2).strip(), m.group(3)
        if iid:
            was = prev.get(iid)
            if was is None or was[0] == ticked:
                continue
            it = S.get(conn, int(iid))
            if not it or it["kind"] != kind:
                continue
            if field_value(it) != was[1]:
                log.append(f"conflict {rel} #{iid}: changed in MERKUR too, MERKUR wins")
                continue
            log.append(f"{rel}: {'ticked' if ticked else 'unticked'} #{iid} {one_line(it.get('title') or it.get('name'))}")
            if not dry:
                apply_check(conn, it, ticked)
        elif body and kind in ("todo", "groceries") and old:
            if kind == "todo":
                fields = S.clean("todo", {"title": body, "done": ticked})
            else:
                cat = section if section in S.GROCERY_CATEGORIES else S.guess_grocery_category(body)
                fields = S.clean("groceries", {"name": body, "category": cat, "bought": ticked})
            log.append(f"{rel}: new {kind} item \"{body}\"")
            if not dry:
                S.create(conn, kind, fields)


def build(conn):
    """Every note MERKUR writes: {relative path: (text, kind or None, items with boxes)}."""
    base = app_url()
    users = [r["username"] for r in conn.execute("SELECT username FROM users ORDER BY id")]
    out = {f"{FOLDER}/MERKUR.md": (note_index(base), None, [])}
    t, items = note_todo(conn)
    out[f"{FOLDER}/To Do.md"] = (t, "todo", items)
    t, items = note_groceries(conn)
    out[f"{FOLDER}/Groceries.md"] = (t, "groceries", items)
    t, items = note_wishlist(conn)
    out[f"{FOLDER}/Wishlist.md"] = (t, "wishlist", items)
    for kind, name in GEAR_NOTES.items():
        t, items = note_gear(conn, kind)
        out[f"{FOLDER}/Gear/{name}.md"] = (t, kind, items)
    for it in S.list_kind(conn, "projects"):
        out[f"{FOLDER}/Projects/{safe_name(it.get('name'))}.md"] = (note_project(it, base), None, [])
    out.update(build_kitchen(conn, base))
    months = [r[0] for r in conn.execute("SELECT DISTINCT substr(day,1,7) FROM work_days ORDER BY 1")]
    for m in months:
        out[f"{FOLDER}/Agenda/{m}.md"] = (note_agenda_month(conn, m, users), None, [])
    out[f"{FOLDER}/Agenda/Agenda.md"] = (note_agenda_home(conn, users, months), None, [])
    return out


def sync(conn=None, dry=False, vault=None):
    global VAULT
    if vault:
        VAULT = Path(vault)
    if not VAULT.exists():
        raise SystemExit(f"Vault not found: {VAULT}")
    own = conn is None
    conn = conn or connect()
    log, state = [], load_state()
    try:
        # 1. Obsidian -> MERKUR
        for rel, (_t, kind, _items) in build(conn).items():
            if kind:
                read_back(conn, rel, kind, state, log, dry)
        # 2. MERKUR -> Obsidian (rebuilt after step 1, so new items get their ids)
        notes, wrote = build(conn), 0
        new_state = {"notes": {}, "last_sync": datetime.now().isoformat(timespec="seconds")}
        for rel, (text, kind, items) in notes.items():
            path = VAULT / rel
            checks = {str(it["id"]): [CHECKS[kind][0](it), field_value(it)] for it in items} if kind else {}
            new_state["notes"][rel] = {"sha": sha(text), "checks": checks}
            if path.exists() and path.read_text() == text:
                continue
            wrote += 1
            if not dry:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f".{path.name}.tmp")
                tmp.write_text(text)
                tmp.replace(path)
        # notes for items deleted in MERKUR (only files this sync wrote before)
        for rel in set(state["notes"]) - set(notes):
            p = VAULT / rel
            if p.exists():
                log.append(f"removed {rel} (gone from MERKUR)")
                if not dry:
                    p.unlink()
        log.append(f"wrote {wrote} of {len(notes)} notes")
        if not dry:
            STATE.write_text(json.dumps(new_state, indent=1))
    finally:
        if own:
            conn.close()
    if not dry:
        with LOG.open("a") as f:
            for l in log:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {l}\n")
    return log


if __name__ == "__main__":
    for line in sync(dry="--dry-run" in sys.argv):
        print(line)
