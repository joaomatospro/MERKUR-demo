"""Kitchen > Cocktails > My bar: tick the bottles at home and see which cocktails you can make with them."""
import re
import unicodedata
from urllib.parse import quote

from . import store as S
from .server import e, page

BAR_SCHEMA = """
CREATE TABLE IF NOT EXISTS bar (
    name    TEXT PRIMARY KEY,           -- an ingredient key, see INGREDIENTS
    have    INTEGER NOT NULL DEFAULT 0,
    custom  INTEGER NOT NULL DEFAULT 0  -- added by hand on the page
);
CREATE TABLE IF NOT EXISTS bar_seeded (
    title   TEXT PRIMARY KEY            -- a classic already put in Cocktails once, so deleting it keeps it gone
);
"""

# shelf -> [(key, words that mean it in an ingredient line)]. The longest word found in a line wins,
# so "orange bitters" is not read as an orange and "coconut cream" not as cream.
INGREDIENTS = [
    ("Spirits", [
        ("gin", "gin"), ("vodka", "vodka"),
        ("white rum", "white rum, light rum, silver rum, rum blanco, blanco rum"),
        ("dark rum", "dark rum, aged rum, gold rum, golden rum, black rum, añejo rum"),
        ("spiced rum", "spiced rum"), ("rum", "rum"),
        ("tequila", "tequila"), ("mezcal", "mezcal"),
        ("bourbon", "bourbon, bourbon whiskey"), ("rye whiskey", "rye, rye whiskey"),
        ("scotch", "scotch, scotch whisky"), ("irish whiskey", "irish whiskey"), ("whisky", "whisky, whiskey"),
        ("cognac", "cognac"), ("brandy", "brandy"), ("cachaça", "cachaça"), ("pisco", "pisco"),
        ("absinthe", "absinthe"),
    ]),
    ("Liqueurs and vermouth", [
        ("sweet vermouth", "sweet vermouth, rosso vermouth, red vermouth, vermouth rosso"),
        ("dry vermouth", "dry vermouth, white vermouth, vermouth"),
        ("campari", "campari"), ("aperol", "aperol"),
        ("triple sec", "triple sec, cointreau, orange liqueur, curaçao, orange curaçao, grand marnier"),
        ("blue curaçao", "blue curaçao"), ("amaretto", "amaretto, disaronno"),
        ("coffee liqueur", "coffee liqueur, kahlua, kahlúa, tia maria"),
        ("maraschino", "maraschino, maraschino liqueur"), ("green chartreuse", "chartreuse, green chartreuse"),
        ("elderflower", "elderflower, st-germain, st germain, elderflower liqueur, elderflower syrup, elderflower cordial"),
        ("crème de cassis", "crème de cassis, cassis"), ("crème de mûre", "crème de mûre, blackberry liqueur"),
        ("irish cream", "irish cream, baileys"), ("limoncello", "limoncello"), ("licor beirão", "licor beirão, beirão"),
        ("ginjinha", "ginjinha, ginja"), ("peach schnapps", "peach schnapps, peach liqueur"),
        ("lillet blanc", "lillet, lillet blanc"), ("drambuie", "drambuie"), ("amaro", "amaro, amaro nonino, averna"),
        ("crème de violette", "crème de violette, violette"), ("crème de menthe", "crème de menthe"),
        ("crème de cacao", "crème de cacao"), ("raspberry liqueur", "raspberry liqueur, chambord"),
    ]),
    ("Wine and bubbles", [
        ("sparkling wine", "sparkling wine, prosecco, champagne, cava, espumante"),
        ("white port", "white port, porto branco"), ("red wine", "red wine"), ("white wine", "white wine"),
        ("beer", "beer, lager"),
    ]),
    ("Mixers", [
        ("soda water", "soda water, club soda, sparkling water, carbonated water, soda"),
        ("tonic water", "tonic, tonic water"), ("ginger beer", "ginger beer"), ("ginger ale", "ginger ale"),
        ("cola", "cola, coke"), ("lemon soda", "lemon soda, lemonade, sprite, 7up, lemon-lime soda"),
        ("grapefruit soda", "grapefruit soda, pink grapefruit soda"),
        ("orange juice", "orange juice"), ("pineapple juice", "pineapple juice, pineapple"),
        ("cranberry juice", "cranberry juice, cranberry"), ("grapefruit juice", "grapefruit juice"),
        ("tomato juice", "tomato juice"), ("coconut cream", "coconut cream, cream of coconut, coconut milk"),
        ("cream", "cream, heavy cream, double cream, single cream"), ("milk", "milk"),
        ("coffee", "coffee, espresso"), ("eggs", "egg, egg white, egg yolk, aquafaba"),
    ]),
    ("Fruit and herbs", [
        ("lemons", "lemon, lemon juice, lemon peel, lemon twist"), ("limes", "lime, lime juice, lime wedge"),
        ("oranges", "orange, orange peel, orange slice, orange twist"), ("mint", "mint, mint leaves"),
        ("cucumber", "cucumber"), ("berries", "berries, strawberries, strawberry, raspberries, raspberry, blackberries"),
        ("celery", "celery"), ("olives", "olive"), ("ginger", "ginger, fresh ginger, ginger syrup"),
        ("peaches", "peach, peach purée, white peach purée"),
    ]),
    ("Syrups, bitters and spice", [
        ("angostura bitters", "angostura, angostura bitters, aromatic bitters, bitters"),
        ("orange bitters", "orange bitters"), ("peychaud's bitters", "peychaud's, peychauds"),
        ("grenadine", "grenadine"), ("honey", "honey, honey syrup"), ("agave syrup", "agave, agave syrup, agave nectar"),
        ("orgeat", "orgeat, almond syrup"), ("worcestershire sauce", "worcestershire"),
        ("hot sauce", "tabasco, hot sauce"), ("nutmeg", "nutmeg"), ("cinnamon", "cinnamon"),
    ]),
]
# always in the kitchen, so never asked about
STAPLES = {"ice": "ice, crushed ice, ice cubes", "water": "water, hot water", "sugar": "sugar, brown sugar, sugar cube, caster sugar",
           "simple syrup": "simple syrup, sugar syrup, syrup, gomme", "salt": "salt", "pepper": "pepper, black pepper"}
# a recipe that asks for the general bottle is happy with any of these
ANY_OF = {"rum": ["white rum", "dark rum", "spiced rum"], "whisky": ["bourbon", "rye whiskey", "scotch", "irish whiskey"],
          "brandy": ["cognac"], "triple sec": ["blue curaçao"], "orange juice": ["oranges"]}

SHELF = {k: shelf for shelf, items in INGREDIENTS for k, _w in items}


def plain(s):
    """lower case, no accents, single spaces"""
    s = unicodedata.normalize("NFKD", str(s).lower())
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).replace("’", "'").split())


WORDS = sorted([(plain(w), k) for _s, items in INGREDIENTS for k, ws in items for w in ws.split(", ")]
               + [(plain(w), "") for ws in STAPLES.values() for w in ws.split(", ")], key=lambda x: -len(x[0]))
AMOUNT = re.compile(r"^(?:[\d½¼¾⅓⅔⅛⁄.,/–-]+|about|approx|roughly|a|an|ml|cl|dl|l|oz|g|tsp|tbsp|teaspoons?|tablespoons?|bar ?spoons?|"
                    r"dash(?:es)?|drops?|splash(?:es)?|cups?|parts?|shots?|measures?|jiggers?|pinch(?:es)?|handful|"
                    r"slices?|wedges?|sprigs?|leaves|of|top(?: up)?|fill(?: up)?|with|fresh(?:ly)?|squeezed|chilled|cold|hot)\b\s*")


def find(line, extra=()):
    """The ingredient key a recipe line asks for: '' for kitchen staples, None when the line is not an ingredient."""
    p = plain(line)
    if "optional" in p or "to taste" in p:
        return None
    p = re.sub(r"\(.*?\)", " ", p).strip(" -•*")
    if not p or p.endswith(":"):
        return None
    best = None
    for w, k in sorted(list(WORDS) + [(plain(x), x) for x in extra], key=lambda x: -len(x[0])):
        if re.search(r"(?<![a-z])" + re.escape(w) + r"(?:e?s)?(?![a-z])", p):
            best = k
            break
    if best is not None:
        return best
    while True:  # not a known bottle: the line without its amount becomes its own thing to tick
        q = AMOUNT.sub("", p, count=1).strip(" ,.")
        if q == p:
            break
        p = q
    return p[:40] or None


def needs(text, extra=()):
    out = []
    for l in str(text or "").splitlines():
        k = find(l, extra)
        if k and k not in out:
            out.append(k)
    return out


def label(k):
    return k[:1].upper() + k[1:]


def init(conn):
    conn.executescript(BAR_SCHEMA)


def bar_rows(conn):
    init(conn)
    return {r[0]: (bool(r[1]), bool(r[2])) for r in conn.execute("SELECT name, have, custom FROM bar")}


def save(conn, form):
    """Back to the page after a tick, an added bottle or a removed one."""
    init(conn)
    rows = bar_rows(conn)
    if form.get("remove"):
        conn.execute("DELETE FROM bar WHERE name=?", (form["remove"],))
    else:
        have = {x.strip() for x in form.get("have_list", []) if x.strip()}
        for k in set(rows) | have:
            conn.execute("INSERT INTO bar(name, have, custom) VALUES (?,?,0) ON CONFLICT(name) DO UPDATE SET have=excluded.have",
                         (k, int(k in have)))
        new = plain(form.get("add", "")).strip()[:40]
        if new:
            known = find(new)
            k = known if known else new
            conn.execute("INSERT INTO bar(name, have, custom) VALUES (?,1,?) ON CONFLICT(name) DO UPDATE SET have=1",
                         (k, int(k not in SHELF)))
    conn.commit()
    return "/cocktails?show=bar" + ("&mine=1" if form.get("mine") == "1" else "")


def has(k, have):
    return k in have or any(x in have for x in ANY_OF.get(k, []))


def seed(conn):
    """Puts every classic in Cocktails once (new ones too when the list grows). Returns how many were added."""
    init(conn)
    done = {r[0] for r in conn.execute("SELECT title FROM bar_seeded")}
    saved = {plain(it.get("title") or "") for it in S.list_kind(conn, "cocktails")}
    n = 0
    for c in CLASSICS:
        t = plain(c["title"])
        if t in done:
            continue
        if t not in saved:
            S.create(conn, "cocktails", S.clean("cocktails", c))
            n += 1
        conn.execute("INSERT OR IGNORE INTO bar_seeded(title) VALUES (?)", (t,))
    conn.commit()
    return n


def cocktails(conn, mine_only):
    """Your saved cocktails, then any classic not in Cocktails (only before seeding, or one you deleted is left out)."""
    saved = [dict(it, href=f"/cocktails/{it['id']}", own=True) for it in S.list_kind(conn, "cocktails")]
    if mine_only:
        return saved
    titles = {plain(it.get("title") or "") for it in saved} | {r[0] for r in conn.execute("SELECT title FROM bar_seeded")}
    return saved + [dict(c, href="/cocktails?show=bar&classic=" + quote(slug(c["title"])), own=False)
                    for c in CLASSICS if plain(c["title"]) not in titles]


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", plain(t)).strip("-")


def classic(name):
    return next((c for c in CLASSICS if slug(c["title"]) == name), None) if name else None


def classic_prefill(name):
    """Fills the New cocktail form from a classic, so it can be saved and changed."""
    c = classic(name)
    return dict(c) if c else None


CLASSIC_TAG = '<div class="tags"><span class="tag">classic</span></div>'


def drink_card(c, missing):
    info = " · ".join(e(x) for x in (c.get("spirit") if c.get("spirit") not in ("none", "other") else "", c.get("glass")) if x)
    need = f'<p>Need: <b>{", ".join(e(label(m)) for m in missing)}</b></p>' if missing else ""
    return (f'<a class="item" href="{e(c["href"])}"><div><h3>{e(c.get("title") or "(untitled)")}</h3>'
            f'{f"<p>{info}</p>" if info else ""}{need}{"" if c["own"] else CLASSIC_TAG}</div></a>')


BAR_CSS = """<style>
.bar-form .shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:2px 10px}
.bar-form label.check{font-size:15px;padding:5px 0}
.bar-form .custom{display:flex;align-items:center;justify-content:space-between;gap:6px}
.bar-form .custom button.x{padding:2px 8px}
.bar-form h2{margin:18px 0 4px}
.bar-add{display:flex;gap:8px}.bar-add input{flex:1 1 auto;width:auto}.bar-add button{flex:none;width:auto}
.bar-jump{display:none}
details.card summary{color:var(--quiet);font-weight:600;font-size:15px}details.card[open] summary{margin-bottom:10px}
@media (max-width:820px){.bar-jump{display:inline}}
.have{color:var(--accent)}.miss{color:var(--quiet)}
.bar-results{display:flex;flex-direction:column;gap:14px}
</style>"""

BAR_JS = """<script>
(function(){
  var f = document.getElementById('bar');
  if (!f || !window.fetch) return;
  var save = f.querySelector('.bar-save'); if (save) save.style.display = 'none';
  f.addEventListener('change', function(ev){
    if (ev.target.type !== 'checkbox') return;
    fetch(f.action, {method: 'POST', body: new URLSearchParams(new FormData(f))}).then(function(r){ return r.text(); }).then(function(t){
      var d = new DOMParser().parseFromString(t, 'text/html');
      ['bar-results', 'bar-count'].forEach(function(id){
        var a = document.getElementById(id), b = d.getElementById(id);
        if (a && b) a.innerHTML = b.innerHTML;
      });
    });
  });
})();
</script>"""


def bar_page(conn, q, msg=""):
    if q.get("show", [""])[0] == "photos":
        from .cocktail_photos import photos_page
        return photos_page(conn, q, msg)
    seed(conn)
    rows = bar_rows(conn)
    have = {k for k, (h, _c) in rows.items() if h}
    mine = q.get("mine", [""])[0] == "1"
    customs = sorted(k for k, (_h, c) in rows.items() if c)
    pick = classic(q.get("classic", [""])[0])
    if pick:
        return classic_page(pick, have, customs)

    drinks = cocktails(conn, mine)
    groups = {0: [], 1: [], 2: []}
    other = []  # things the saved recipes ask for that are not on any shelf
    for c in drinks:
        ks = needs(c.get("ingredients"), customs)
        if c["own"]:
            other += [k for k in ks if k not in SHELF and k not in customs and k not in other]
        if not ks:
            continue
        missing = [k for k in ks if not has(k, have)]
        if len(missing) in groups:
            groups[len(missing)].append(drink_card(c, missing))

    def box(k):
        return (f'<label class="check"><input type="checkbox" name="have" value="{e(k)}"{" checked" if k in have else ""}> {e(label(k))}</label>')

    shelves = ""
    for shelf, items in INGREDIENTS:
        shelves += f'<h2>{e(shelf)}</h2><div class="shelf">{"".join(box(k) for k, _w in items)}</div>'
    if customs or other:
        rows_html = "".join(f'<div class="custom">{box(k)}<button class="x" name="remove" value="{e(k)}" title="Remove from the list">×</button></div>' for k in customs)
        rows_html += "".join(box(k) for k in sorted(other))
        shelves += f'<h2>Other</h2><div class="shelf">{rows_html}</div>'
    form = (f'<section class="card"><form id="bar" class="bar-form" method="post" action="/cocktails/bar">'
            f'<input type="hidden" name="mine" value="{"1" if mine else ""}">'
            '<div class="bar-add"><input name="add" placeholder="Add a bottle, e.g. Licor 43"><button>Add</button></div>'
            f'<p class="sub small" id="bar-count">{len(have)} ticked. Ice, sugar, simple syrup, water and salt always count as there.'
            f'<a class="bar-jump" href="#bar-results"> See the {len(groups[0])} you can make ↓</a></p>'
            f'{shelves}<button class="bar-save">Save</button></form></section>')

    def section(title, cards, empty):
        return (f'<section class="card"><h2>{title} · {len(cards)}</h2>'
                + (f'<div class="grid">{"".join(cards)}</div>' if cards else f'<p class="sub">{empty}</p>') + "</section>")
    results = (section("You can make now", groups[0], "Nothing yet. Tick what you have on the left.")
               + section("Missing one thing", groups[1], "Nothing is one bottle away.")
               + (f'<details class="card"><summary>Missing two · {len(groups[2])}</summary><div class="grid">{"".join(groups[2])}</div></details>'
                  if groups[2] else ""))
    toggle = ""
    if any(not c["own"] for c in cocktails(conn, False)):
        toggle = ('<a href="/cocktails?show=bar">Include the classics</a>' if mine
                  else '<a href="/cocktails?show=bar&mine=1">Only my recipes</a>')
    right = f'<div class="bar-results">{f"<p class=sub>{toggle}</p>" if toggle else ""}<div id="bar-results" class="bar-results">{results}</div></div>'
    tabs = tabs_html("bar")
    from .pages import cols, flash, header
    return page("cocktails", "My bar", BAR_CSS + header("Cocktails") + tabs + flash(msg) + cols(form, right) + BAR_JS)


def tabs_html(active):
    return ('<nav class="tabs">' + f'<a href="/cocktails" class="{"on" if active == "all" else ""}">All cocktails</a>'
            f'<a href="/cocktails?show=bar" class="{"on" if active == "bar" else ""}">My bar</a>'
            f'<a href="/cocktails?show=photos" class="{"on" if active == "photos" else ""}">Photos</a></nav>')


def classic_page(c, have, customs):
    from .pages import cols, header
    ingr = ""
    for l in str(c["ingredients"]).splitlines():
        k = find(l, customs)
        mark = '<span class="have">✓</span> ' if not k or has(k, have) else '<span class="miss">○</span> '
        ingr += f"<li>{mark}{e(l)}</li>"
    steps = "".join(f"<li>{e(s)}</li>" for s in str(c["steps"]).splitlines())
    info = " · ".join(e(x) for x in (c.get("glass"), "garnish: " + c["garnish"] if c.get("garnish") else "") if x)
    actions = (f'<div class="actions"><a class="btn new-btn" href="/cocktails?new=1&classic={quote(slug(c["title"]))}">Save to my cocktails</a>'
               '<a class="btn" href="/cocktails?show=bar">Back to my bar</a></div>')
    left = (f'<section class="card"><p class="sub">Classic · {info}</p></section>'
            f'<section class="card"><h2>Ingredients</h2><ul class="ingredients" style="list-style:none;padding-left:0">{ingr}</ul></section>')
    right = f'<section class="card"><h2>Method</h2><ol class="steps">{steps}</ol></section>'
    return page("cocktails", c["title"], BAR_CSS + header(c["title"]) + actions + cols(left, right))


def _c(title, spirit, glass, garnish, ingredients, steps):
    return {"title": title, "spirit": spirit, "glass": glass, "garnish": garnish, "tags": "classic",
            "ingredients": "\n".join(ingredients), "steps": "\n".join(steps)}


STIR = "Stir with ice for about 30 seconds."
SHAKE = "Shake hard with ice."
CLASSICS = [
    _c("Negroni", "gin", "Rocks glass", "orange peel", ["30 ml gin", "30 ml Campari", "30 ml sweet vermouth"],
       ["Stir everything with ice.", "Strain over fresh ice.", "Twist the orange peel over the glass."]),
    _c("Boulevardier", "whisky", "Rocks glass", "orange peel", ["45 ml bourbon", "30 ml Campari", "30 ml sweet vermouth"],
       ["Stir everything with ice.", "Strain over a large ice cube."]),
    _c("Americano", "liqueur", "Highball", "orange slice", ["30 ml Campari", "30 ml sweet vermouth", "Soda water to top"],
       ["Build Campari and vermouth over ice.", "Top with soda water and stir once."]),
    _c("Old Fashioned", "whisky", "Rocks glass", "orange peel", ["60 ml bourbon", "1 sugar cube", "2 dashes Angostura bitters", "1 splash water"],
       ["Muddle the sugar with the bitters and water.", "Add the bourbon and a large ice cube.", "Stir until cold."]),
    _c("Manhattan", "whisky", "Coupe", "cocktail cherry", ["50 ml rye whiskey", "20 ml sweet vermouth", "1 dash Angostura bitters"],
       [STIR, "Strain into a chilled coupe."]),
    _c("Dry Martini", "gin", "Martini glass", "olive or lemon twist", ["60 ml gin", "10 ml dry vermouth"],
       [STIR, "Strain into a chilled glass."]),
    _c("Vodka Martini", "vodka", "Martini glass", "olive or lemon twist", ["60 ml vodka", "10 ml dry vermouth"],
       [STIR, "Strain into a chilled glass."]),
    _c("Gin & Tonic", "gin", "Balloon glass", "lime wedge", ["50 ml gin", "150 ml tonic water", "Ice"],
       ["Fill the glass with ice.", "Add gin, then top with tonic.", "Stir once gently."]),
    _c("Tom Collins", "gin", "Highball", "lemon slice", ["45 ml gin", "30 ml lemon juice", "15 ml simple syrup", "60 ml soda water"],
       ["Shake gin, lemon and syrup with ice.", "Strain into an ice-filled glass and top with soda."]),
    _c("Gimlet", "gin", "Coupe", "lime wheel", ["60 ml gin", "20 ml lime juice", "15 ml simple syrup"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("French 75", "gin", "Flute", "lemon twist", ["30 ml gin", "15 ml lemon juice", "15 ml simple syrup", "60 ml champagne"],
       ["Shake gin, lemon and syrup with ice.", "Strain into a flute and top with champagne."]),
    _c("Bramble", "gin", "Rocks glass", "blackberry", ["40 ml gin", "20 ml lemon juice", "10 ml simple syrup", "15 ml crème de mûre"],
       ["Shake gin, lemon and syrup with ice.", "Strain over crushed ice.", "Drizzle the crème de mûre on top."]),
    _c("Last Word", "gin", "Coupe", "", ["22 ml gin", "22 ml green Chartreuse", "22 ml maraschino liqueur", "22 ml lime juice"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Daiquiri", "rum", "Coupe", "lime wheel", ["60 ml white rum", "20 ml lime juice", "15 ml simple syrup"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Mojito", "rum", "Highball", "mint sprig", ["45 ml white rum", "20 ml lime juice", "6 mint leaves", "2 tsp sugar", "Soda water to top"],
       ["Gently muddle mint, sugar and lime.", "Add rum and crushed ice.", "Top with soda and stir."]),
    _c("Cuba Libre", "rum", "Highball", "lime wedge", ["50 ml white rum", "120 ml cola", "10 ml lime juice"],
       ["Build over ice.", "Stir gently."]),
    _c("Dark 'n' Stormy", "rum", "Highball", "lime wedge", ["60 ml dark rum", "100 ml ginger beer", "10 ml lime juice"],
       ["Fill the glass with ice and add ginger beer and lime.", "Float the rum on top."]),
    _c("Piña Colada", "rum", "Hurricane glass", "pineapple wedge", ["50 ml white rum", "30 ml coconut cream", "50 ml pineapple juice"],
       ["Blend with a cup of crushed ice until smooth.", "Pour into the glass."]),
    _c("Mai Tai", "rum", "Rocks glass", "mint sprig and lime shell", ["40 ml dark rum", "20 ml lime juice", "15 ml orange curaçao", "15 ml orgeat", "7 ml simple syrup"],
       [SHAKE, "Strain over crushed ice."]),
    _c("Caipirinha", "other", "Rocks glass", "", ["60 ml cachaça", "1 lime, cut in wedges", "2 tsp sugar"],
       ["Muddle the lime with the sugar in the glass.", "Fill with crushed ice, add cachaça and stir."]),
    _c("Caipiroska", "vodka", "Rocks glass", "", ["60 ml vodka", "1 lime, cut in wedges", "2 tsp sugar"],
       ["Muddle the lime with the sugar in the glass.", "Fill with crushed ice, add vodka and stir."]),
    _c("Margarita", "tequila", "Coupe", "salt rim and lime wheel", ["50 ml tequila", "20 ml triple sec", "15 ml lime juice", "Salt for the rim"],
       ["Salt half the rim of the glass.", SHAKE, "Strain into the glass."]),
    _c("Paloma", "tequila", "Highball", "lime wedge", ["50 ml tequila", "15 ml lime juice", "1 pinch salt", "100 ml grapefruit soda"],
       ["Build over ice.", "Stir gently."]),
    _c("Tequila Sunrise", "tequila", "Highball", "orange slice", ["45 ml tequila", "90 ml orange juice", "15 ml grenadine"],
       ["Build tequila and orange juice over ice.", "Pour the grenadine slowly so it sinks."]),
    _c("Moscow Mule", "vodka", "Copper mug", "lime wedge", ["45 ml vodka", "120 ml ginger beer", "10 ml lime juice"],
       ["Build over ice.", "Stir gently."]),
    _c("Cosmopolitan", "vodka", "Martini glass", "orange twist", ["40 ml vodka", "15 ml triple sec", "15 ml lime juice", "30 ml cranberry juice"],
       [SHAKE, "Strain into a chilled glass."]),
    _c("Espresso Martini", "vodka", "Martini glass", "3 coffee beans", ["50 ml vodka", "30 ml coffee liqueur", "30 ml fresh espresso", "10 ml simple syrup"],
       ["Shake very hard with ice.", "Double strain into a chilled glass."]),
    _c("White Russian", "vodka", "Rocks glass", "", ["50 ml vodka", "20 ml coffee liqueur", "30 ml cream"],
       ["Build vodka and coffee liqueur over ice.", "Float the cream on top."]),
    _c("Screwdriver", "vodka", "Highball", "orange slice", ["50 ml vodka", "100 ml orange juice"], ["Build over ice and stir."]),
    _c("Bloody Mary", "vodka", "Highball", "celery stick and lemon", ["45 ml vodka", "90 ml tomato juice", "15 ml lemon juice",
                                                                        "2 dashes Worcestershire sauce", "2 dashes Tabasco", "Salt and pepper"],
       ["Roll everything gently between two shakers with ice.", "Strain into an ice-filled glass."]),
    _c("Whiskey Sour", "whisky", "Rocks glass", "orange slice and cherry", ["45 ml bourbon", "25 ml lemon juice", "20 ml simple syrup", "1 egg white (optional)"],
       ["Shake everything without ice first.", "Shake again with ice.", "Strain over fresh ice."]),
    _c("Irish Coffee", "whisky", "Irish coffee glass", "", ["40 ml Irish whiskey", "90 ml hot coffee", "1 tsp brown sugar", "30 ml lightly whipped cream"],
       ["Stir the sugar into the hot coffee and whiskey.", "Float the cream on top over a spoon."]),
    _c("Sidecar", "brandy", "Coupe", "sugar rim", ["50 ml cognac", "20 ml triple sec", "20 ml lemon juice"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Pisco Sour", "brandy", "Coupe", "drops of Angostura on the foam", ["60 ml pisco", "30 ml lime juice", "20 ml simple syrup", "1 egg white", "3 dashes Angostura bitters"],
       ["Shake without ice, then with ice.", "Strain into a coupe and drop the bitters on the foam."]),
    _c("Amaretto Sour", "liqueur", "Rocks glass", "lemon slice and cherry", ["45 ml amaretto", "30 ml lemon juice", "10 ml simple syrup", "1 egg white (optional)"],
       ["Shake without ice, then with ice.", "Strain over fresh ice."]),
    _c("Aperol Spritz", "liqueur", "Wine glass", "orange slice", ["90 ml prosecco", "60 ml Aperol", "1 splash soda water"],
       ["Fill the glass with ice.", "Add prosecco, then Aperol, then soda.", "Stir once."]),
    _c("Hugo", "wine", "Wine glass", "mint and lime", ["100 ml prosecco", "20 ml elderflower syrup", "Soda water to top", "4 mint leaves", "1 lime wedge"],
       ["Lightly clap the mint and put it in the glass with ice.", "Add elderflower and prosecco, top with soda."]),
    _c("Kir Royale", "wine", "Flute", "", ["10 ml crème de cassis", "90 ml champagne"], ["Pour the cassis into the flute.", "Top with champagne."]),
    _c("Mimosa", "wine", "Flute", "", ["75 ml sparkling wine", "75 ml orange juice"], ["Pour the orange juice into the flute.", "Top with sparkling wine."]),
    _c("Porto Tónico", "wine", "Highball", "orange slice and mint", ["50 ml white port", "100 ml tonic water"],
       ["Fill the glass with ice.", "Add the port and top with tonic.", "Stir once."]),
    _c("Long Island Iced Tea", "other", "Highball", "lemon slice", ["15 ml vodka", "15 ml gin", "15 ml white rum", "15 ml tequila", "15 ml triple sec",
                                                                   "25 ml lemon juice", "15 ml simple syrup", "Cola to top"],
       ["Shake everything except the cola with ice.", "Strain into an ice-filled glass and top with cola."]),
    _c("Sazerac", "whisky", "Rocks glass", "lemon peel", ["60 ml rye whiskey", "1 sugar cube", "3 dashes Peychaud's bitters", "1 dash absinthe to rinse the glass"],
       ["Rinse a chilled glass with absinthe and pour it out.", "Muddle the sugar with the bitters, add rye and stir with ice.", "Strain into the glass."]),
    _c("Mint Julep", "whisky", "Julep cup", "mint sprig", ["60 ml bourbon", "10 ml simple syrup", "8 mint leaves"],
       ["Gently press the mint with the syrup.", "Add bourbon and fill with crushed ice.", "Stir until the cup frosts."]),
    _c("Rob Roy", "whisky", "Coupe", "cocktail cherry", ["50 ml scotch", "25 ml sweet vermouth", "1 dash Angostura bitters"],
       [STIR, "Strain into a chilled coupe."]),
    _c("Penicillin", "whisky", "Rocks glass", "candied ginger", ["50 ml scotch", "20 ml lemon juice", "20 ml honey syrup", "3 slices fresh ginger"],
       ["Muddle the ginger in the shaker.", "Add the rest and shake with ice.", "Strain over a large ice cube."]),
    _c("Rusty Nail", "whisky", "Rocks glass", "lemon twist", ["45 ml scotch", "25 ml Drambuie"], ["Stir with ice in the glass."]),
    _c("Godfather", "whisky", "Rocks glass", "", ["45 ml scotch", "25 ml amaretto"], ["Stir with ice in the glass."]),
    _c("Paper Plane", "whisky", "Coupe", "", ["25 ml bourbon", "25 ml Aperol", "25 ml amaro", "25 ml lemon juice"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Gold Rush", "whisky", "Rocks glass", "lemon twist", ["60 ml bourbon", "25 ml lemon juice", "20 ml honey syrup"],
       [SHAKE, "Strain over a large ice cube."]),
    _c("Aviation", "gin", "Coupe", "cocktail cherry", ["45 ml gin", "15 ml maraschino liqueur", "5 ml crème de violette", "15 ml lemon juice"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Clover Club", "gin", "Coupe", "raspberries", ["45 ml gin", "15 ml lemon juice", "15 ml raspberry syrup", "1 egg white"],
       ["Shake without ice, then with ice.", "Strain into a chilled coupe."]),
    _c("Gin Fizz", "gin", "Highball", "lemon slice", ["45 ml gin", "30 ml lemon juice", "10 ml simple syrup", "Soda water to top"],
       ["Shake gin, lemon and syrup with ice.", "Strain into a glass without ice and top with soda."]),
    _c("Southside", "gin", "Coupe", "mint leaf", ["60 ml gin", "25 ml lime juice", "15 ml simple syrup", "6 mint leaves"],
       [SHAKE, "Double strain into a chilled coupe."]),
    _c("Bee's Knees", "gin", "Coupe", "lemon twist", ["60 ml gin", "20 ml lemon juice", "20 ml honey syrup"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Corpse Reviver No. 2", "gin", "Coupe", "orange peel", ["22 ml gin", "22 ml Lillet Blanc", "22 ml triple sec", "22 ml lemon juice", "1 dash absinthe"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Black Russian", "vodka", "Rocks glass", "", ["50 ml vodka", "20 ml coffee liqueur"], ["Stir over ice in the glass."]),
    _c("Lemon Drop", "vodka", "Martini glass", "sugar rim", ["45 ml vodka", "15 ml triple sec", "25 ml lemon juice", "10 ml simple syrup"],
       ["Sugar the rim of the glass.", SHAKE, "Strain into the glass."]),
    _c("Sex on the Beach", "vodka", "Highball", "orange slice", ["40 ml vodka", "20 ml peach schnapps", "40 ml orange juice", "40 ml cranberry juice"],
       ["Build over ice.", "Stir gently."]),
    _c("French Martini", "vodka", "Martini glass", "raspberry", ["45 ml vodka", "15 ml raspberry liqueur", "45 ml pineapple juice"],
       ["Shake hard with ice for a foamy top.", "Strain into a chilled glass."]),
    _c("Hemingway Daiquiri", "rum", "Coupe", "lime wheel", ["60 ml white rum", "15 ml grapefruit juice", "10 ml maraschino liqueur", "20 ml lime juice"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Planter's Punch", "rum", "Highball", "orange slice and cherry", ["45 ml dark rum", "20 ml lime juice", "15 ml simple syrup", "10 ml grenadine", "2 dashes Angostura bitters", "Soda water to top"],
       ["Shake everything but the soda with ice.", "Strain over ice and top with a little soda."]),
    _c("Tommy's Margarita", "tequila", "Rocks glass", "lime wheel", ["60 ml tequila", "30 ml lime juice", "15 ml agave syrup"],
       [SHAKE, "Strain over fresh ice."]),
    _c("El Diablo", "tequila", "Highball", "lime wedge", ["45 ml tequila", "15 ml crème de cassis", "15 ml lime juice", "Ginger beer to top"],
       ["Shake tequila, cassis and lime with ice.", "Strain over ice and top with ginger beer."]),
    _c("Oaxaca Old Fashioned", "tequila", "Rocks glass", "orange peel", ["45 ml tequila", "15 ml mezcal", "5 ml agave syrup", "2 dashes Angostura bitters"],
       ["Stir everything with ice.", "Strain over a large ice cube."]),
    _c("Brandy Alexander", "brandy", "Coupe", "grated nutmeg", ["30 ml cognac", "30 ml crème de cacao", "30 ml cream"],
       [SHAKE, "Strain into a coupe and grate nutmeg on top."]),
    _c("Grasshopper", "liqueur", "Coupe", "mint leaf", ["30 ml crème de menthe", "30 ml crème de cacao", "30 ml cream"],
       [SHAKE, "Strain into a chilled coupe."]),
    _c("Bellini", "wine", "Flute", "", ["50 ml white peach purée", "100 ml prosecco"], ["Pour the purée into the flute.", "Top slowly with prosecco and stir gently."]),
    _c("Sangria", "wine", "Jug", "orange and lemon slices", ["750 ml red wine", "60 ml brandy", "120 ml orange juice", "1 orange, sliced", "1 lemon, sliced", "2 tbsp sugar", "Soda water to top"],
       ["Mix wine, brandy, juice, sugar and fruit in a jug.", "Chill for at least an hour.", "Serve over ice with a splash of soda."]),
    _c("Beirão Tónico", "liqueur", "Balloon glass", "lime peel and mint", ["50 ml Licor Beirão", "150 ml tonic water"],
       ["Fill the glass with ice.", "Add Licor Beirão and top with tonic.", "Stir once."]),
]
