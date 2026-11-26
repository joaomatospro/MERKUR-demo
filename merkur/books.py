"""Books: look a book up by its ISBN and keep its cover in data/media.

Only the ISBN is sent: to Open Library, Almedina, IberLibro and a DuckDuckGo search, then the pages it finds. What comes back is kept on this Mac,
and books can always be typed in by hand without the internet.
"""
import html
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from . import ai
from . import store as S

OPEN_LIBRARY = "https://openlibrary.org/api/books?format=json&jscmd=data&bibkeys=ISBN:"
OL_COVER = "https://covers.openlibrary.org/b/isbn/{}-L.jpg?default=false"
OL_SEARCH = "https://openlibrary.org/search.json?fields=title,subtitle,author_name,publisher,first_publish_year,publish_year,number_of_pages_median,cover_i,subject&isbn="
MAC_CERTS = "/etc/ssl/cert.pem"  # macOS keeps the trusted certificates here; some Python installs do not find them on their own


def clean_isbn(text):
    """'978-0-14-103614-4' -> '9780141036144'; '' when it is not a valid ISBN-10 or ISBN-13."""
    s = re.sub(r"[^0-9Xx]", "", str(text or "")).upper()
    if len(s) == 13 and s.isdigit():
        return s if sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(s)) % 10 == 0 else ""
    if len(s) == 10 and s[:9].isdigit() and (s[9].isdigit() or s[9] == "X"):
        return s if sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(s)) % 11 == 0 else ""
    return ""


def _year(text):
    m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", str(text or ""))
    return int(m.group(1)) if m else None


def from_open_library(data, isbn):
    b = (data or {}).get("ISBN:" + isbn) or {}
    if not b:
        return {}
    title = b.get("title", "")
    if b.get("subtitle"):
        title += ": " + b["subtitle"]
    cover = b.get("cover") or {}
    subjects = [s.get("name", "") if isinstance(s, dict) else str(s) for s in b.get("subjects") or []]
    return {
        "name": title,
        "author": ", ".join(a.get("name", "") for a in b.get("authors") or [] if a.get("name")),
        "publisher": ", ".join(p.get("name", "") for p in b.get("publishers") or [] if p.get("name")),
        "year": _year(b.get("publish_date")),
        "pages": b.get("number_of_pages"),
        "category": subjects[0] if subjects else "",
        "cover_url": cover.get("large") or cover.get("medium") or "",
    }


def fetch(url, timeout=8, limit=8_000_000):
    """(bytes, content type). Retries with the Mac's own certificates when Python cannot check the site's certificate."""
    req = urllib.request.Request(url, headers={"User-Agent": ai.UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(limit), r.headers.get_content_type()
    except Exception as err:
        if "CERTIFICATE_VERIFY_FAILED" not in str(err) or not os.path.exists(MAC_CERTS):
            raise
    ctx = ssl.create_default_context(cafile=MAC_CERTS)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.read(limit), r.headers.get_content_type()


def _get_json(url, tries=3):
    """Busy servers (often a 503 for a moment) get two more tries."""
    for n in range(tries):
        try:
            data, _mime = fetch(url, limit=2_000_000)
            return json.loads(data.decode("utf-8", "replace"))
        except urllib.error.HTTPError as err:
            if err.code not in (500, 502, 503, 504) or n == tries - 1:
                raise
            time.sleep(1.5 * (n + 1))


def from_open_library_search(data):
    docs = (data or {}).get("docs") or []
    if not docs:
        return {}
    d = docs[0]
    title = d.get("title", "")
    if d.get("subtitle"):
        title += ": " + d["subtitle"]
    years = d.get("publish_year") or []
    return {
        "name": title,
        "author": ", ".join(d.get("author_name") or []),
        "publisher": (d.get("publisher") or [""])[0],
        "year": years[0] if len(years) == 1 else None,  # several years are other editions of the same book
        "pages": d.get("number_of_pages_median"),
        "category": (d.get("subject") or [""])[0],
        "cover_url": "https://covers.openlibrary.org/b/id/%s-L.jpg" % d["cover_i"] if d.get("cover_i") else "",
    }


# Portuguese bookshops know Portuguese editions that Open Library lacks. Their search pages are read like a browser would;
# a result only counts when the page shows this very ISBN. Wook, Bertrand, Fnac, Worten and KuantoKusta answer MERKUR
# with a robot check (403), so they are left out (checked from the Mac on 2026-10-11).
SHOPS = [("Almedina", "https://www.almedina.net/catalogsearch/result/?q={}",
          r'href="(https://www\.almedina\.net/[a-z0-9-]+-\d{8,}\.html)"')]
IBERLIBRO = "https://www.iberlibro.com/servlet/SearchResults?isbn={}"  # AbeBooks in euros: second-hand shops worldwide
WEB_SEARCH = "https://html.duckduckgo.com/html/?q={}"
BLOCKED = ("wook.pt", "bertrand.pt", "fnac.pt", "worten.pt", "kuantokusta.pt", "elcorteingles.pt", "amazon.", "goodreads.com")
DEBUG = S.MEDIA.parent / "books-debug"  # pages that gave nothing, kept for fixing the reader; safe to delete


def _page(url):
    data, _mime = fetch(url, limit=3_000_000)
    return data.decode("utf-8", "replace")


def _ld_book(raw):
    """The Book (or Product) described in a page's JSON-LD blocks, or {}."""
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', raw, re.S | re.I):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            continue
        todo = data if isinstance(data, list) else [data]
        while todo:
            d = todo.pop(0)
            if not isinstance(d, dict):
                continue
            todo += [x for x in d.get("@graph") or [] if isinstance(x, dict)]
            kind = d.get("@type")
            kind = kind if isinstance(kind, list) else [kind]
            if "Book" in kind or "Product" in kind:
                return d
    return {}


def _names(v):
    v = v if isinstance(v, list) else [v]
    return ", ".join((x.get("name") if isinstance(x, dict) else str(x)).strip() for x in v if x and (not isinstance(x, dict) or x.get("name")))


def from_shop_page(raw, isbn):
    """Book details from a bookshop's product page; {} unless the page is about this ISBN."""
    digits = re.sub(r"\D", "", raw)
    if isbn not in digits and isbn not in raw:
        return {}
    d = _ld_book(raw)

    def meta(*names):
        for n in names:
            m = re.search(r'<meta[^>]+(?:property|name|itemprop)=["\']' + re.escape(n) + r'["\'][^>]*content=["\']([^"\']*)', raw, re.I) \
                or re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name|itemprop)=["\']' + re.escape(n) + '["\']', raw, re.I)
            if m and m.group(1).strip():
                return html.unescape(m.group(1)).strip()
        return ""
    img = d.get("image")
    img = (img[0] if isinstance(img, list) and img else img) or ""
    img = img.get("url", "") if isinstance(img, dict) else str(img)
    img = img.strip()
    if img.startswith("//"):
        img = "https:" + img
    pages = d.get("numberOfPages")
    try:
        pages = int(str(pages).split()[0]) if pages else None
    except ValueError:
        pages = None
    title = html.unescape(str(d.get("name") or meta("og:title", "twitter:title"))).strip()
    facts = {}  # a shop's "Detalhes" table: <th>Número de páginas</th> <td>256</td>
    for th, td in re.findall(r"<th[^>]*>(.*?)</th>\s*(?:<!--.*?-->\s*)?<td[^>]*>(.*?)</td>", raw, re.S):
        clean = lambda x: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()
        facts[clean(th).lower().rstrip(":")] = clean(td)

    def fact(*names):
        return next((facts[n] for n in names if facts.get(n)), "")
    if not pages:
        m = re.search(r"\d+", fact("número de páginas", "nº de páginas", "n.º de páginas", "páginas", "pages"))
        pages = int(m.group(0)) if m else None
    genre = fact("categorias", "categoria", "tema", "género", "genero", "coleção").split(">")[-1].strip()
    title = re.split(r"\s+[|\-–]\s+(?:wook|bertrand|almedina|fnac|trocaestantes)", title, flags=re.I)[0].strip()
    return {
        "name": title,
        "author": _names(d.get("author")) or meta("book:author", "author"),
        "publisher": _names(d.get("publisher")) or fact("editora", "editor", "publisher"),
        "year": _year(d.get("datePublished") or meta("book:release_date")) or _year(fact("ano", "data de edição", "data de lançamento", "data de publicação")),
        "category": genre[:60],
        "pages": pages,
        "description": re.sub(r"<[^>]+>", " ", html.unescape(str(d.get("description") or meta("og:description", "description")))).strip(),
        "cover_url": img or meta("og:image", "twitter:image"),
    }


def from_shop(name, search, link, isbn):
    raw = _page(search.format(quote(isbn)))
    got = from_shop_page(raw, isbn) if _ld_book(raw) else {}
    if not got.get("name"):  # a list of results: open the first book in it
        m = re.search(link, raw)
        if m:
            url = html.unescape(m.group(1))
            if url.startswith("/"):
                url = re.match(r"https://[^/]+", search).group(0) + url
            raw = _page(url)
            got = from_shop_page(raw, isbn)
    if not got.get("name"):
        try:
            DEBUG.mkdir(parents=True, exist_ok=True)
            (DEBUG / f"{name.lower()}-{isbn}.html").write_text(raw[:400_000])
        except OSError:
            pass
    return got


def from_abebooks(raw, isbn):
    """The listing for this ISBN in an AbeBooks/IberLibro results page (its JSON-LD list); {} when none matches."""
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', raw, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for el in (data.get("itemListElement") or []) if isinstance(data, dict) else []:
            d = (el.get("item") if isinstance(el, dict) else None) or {}
            if isbn not in (str(d.get("isbn", "")), str(d.get("gtin13", ""))):
                continue
            img = str(d.get("image") or "")
            author = _names(d.get("author"))
            if author.count(",") == 1:  # "Andersen, Scott" -> "Scott Andersen"
                author = " ".join(x.strip() for x in reversed(author.split(",")))
            return {"name": html.unescape(str(d.get("name") or "")).strip(), "author": author,
                    "publisher": _names(d.get("publisher")), "cover_url": img}
    return {}


def from_web_search(isbn):
    """Search the web for the ISBN (DuckDuckGo) and read the first result pages that show it."""
    raw = _page(WEB_SEARCH.format(quote(isbn)))
    hits = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S)
    found, tried = {}, 0
    for url, title in hits:
        url = html.unescape(url)
        m = re.search(r"uddg=([^&]+)", url)
        if m:
            from urllib.parse import unquote
            url = unquote(m.group(1))
        if not url.startswith("http"):
            continue
        if any(b in url for b in BLOCKED):
            title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
            if "fnac.pt" in url and not found.get("name"):  # "Title - Format - Author ..." in Fnac's result title
                parts = [x.strip(" .…") for x in title.split(" - ")]
                if len(parts) >= 3:
                    found.setdefault("name", parts[0])
                    found.setdefault("author", parts[-1])
            continue
        if tried >= 4:
            break
        tried += 1
        try:
            got = from_shop_page(_page(url), isbn)
        except Exception:
            continue
        if got.get("name"):
            got.update({k: v for k, v in found.items() if not got.get(k)})
            return got
    return found


def _image_ext(data, mime):
    """'jpg', 'png', 'webp' or 'gif' from the file itself: shops' image servers often say 'binary/octet-stream'."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"GIF8":
        return "gif"
    return ""


def _cover(urls):
    """Download the first real cover image into data/media; returns its name or ''."""
    for url in urls:
        if not url:
            continue
        try:
            data, mime = fetch(url)
        except Exception:
            continue
        ext = _image_ext(data, mime)
        if ext and len(data) > 1500:  # a 1x1 placeholder means no cover
            return S.save_file(data, "cover." + ext)
    return ""


def lookup(isbn, problems=None):
    """Book details for a valid ISBN, with 'photo' set to a downloaded cover when one exists. {} when nothing is found.
    What went wrong with each source is added to `problems` (a list) when given."""
    problems = [] if problems is None else problems
    found = {}
    sources = [("Open Library", lambda: from_open_library(_get_json(OPEN_LIBRARY + quote(isbn)), isbn)),
               ("Open Library search", lambda: from_open_library_search(_get_json(OL_SEARCH + quote(isbn))))]
    sources += [(n, (lambda n=n, s=s, l=l: from_shop(n, s, l, isbn))) for n, s, l in SHOPS]
    sources += [("IberLibro", lambda: from_abebooks(_page(IBERLIBRO.format(quote(isbn))), isbn)),
                ("Web search", lambda: from_web_search(isbn))]
    for name, get in sources:
        if all(found.get(k) for k in ("name", "author", "cover_url", "description", "year", "pages")):  # keep asking until the details are complete
            break
        try:
            got = get()
        except Exception as err:
            problems.append(f"{name}: {err}")
            continue
        if not got.get("name"):
            problems.append(f"{name}: not found")
        for k, v in got.items():
            if v and not found.get(k):
                found[k] = v
            elif k == "cover_url" and v and v != found.get(k):
                found["cover_alt"] = v
    if not found.get("name"):
        return {}
    if problems:
        print("Book lookup for", isbn, "partly failed:", "; ".join(problems), flush=True)
    photo = _cover([found.pop("cover_url", ""), OL_COVER.format(isbn), found.pop("cover_alt", "")])
    out = {k: (v.strip()[:2000] if isinstance(v, str) else v) for k, v in found.items() if v not in ("", None)}
    out["category"] = out.get("category", "")[:60]
    if photo:
        out["photo"] = photo
    return out


def lookup_json(text):
    """For the Look up button: {'ok': True, 'fields': {...}} or {'ok': False, 'error': '...'}."""
    isbn = clean_isbn(text)
    if not isbn:
        return {"ok": False, "error": "That does not look like an ISBN. It is the 10 or 13 digit number by the barcode."}
    problems = []
    found = lookup(isbn, problems)
    if not found:
        print("Book lookup for", isbn, "found nothing:", "; ".join(problems), flush=True)
        return {"ok": False, "error": "No book found online. Add a photo of the cover and press Save: the local AI reads the title and author from it. (" + "; ".join(problems)[:300] + ")"}
    found["isbn"] = isbn
    return {"ok": True, "fields": found}


def fill(fields, form, old):
    """On save: tidy the ISBN, keep a cover the Look up button fetched, and look the book up if it was saved with just an ISBN."""
    isbn = clean_isbn(fields.get("isbn")) or fields.get("isbn")
    if isbn:
        fields["isbn"] = isbn
    cover = str(form.get("cover") or "")
    if not fields.get("photo") and re.fullmatch(r"\d{6}-[0-9a-f]{12}\.[a-z0-9]{1,5}", cover) and (S.MEDIA / cover).is_file():
        fields["photo"] = cover
    if isbn and fields.get("name") == "ISBN " + isbn:  # saved earlier while the lookup found nothing: try again
        fields.pop("name")
    new_isbn = not old or old.get("isbn") != isbn
    if clean_isbn(isbn) and (not fields.get("name") or (not fields.get("photo") and new_isbn)):
        for k, v in lookup(isbn).items():
            if v not in ("", None) and not fields.get(k):
                fields[k] = v
    if not fields.get("name") and fields.get("photo"):
        for k, v in read_cover(fields["photo"]).items():
            if v and not fields.get(k):
                fields[k] = v
    if not fields.get("name") and isbn:
        fields["name"] = "ISBN " + isbn


COVER_PROMPT = ("You read book covers. Answer with JSON only: "
                '{"name": title (with subtitle after a colon), "author": author(s), "publisher": publisher if printed, '
                '"year": year if printed}. Use "" for anything you cannot read. Copy words exactly as printed.')


def read_cover(photo):
    """Title, author and publisher read from a cover photo by the local AI in LM Studio (nothing leaves the Mac)."""
    path = S.MEDIA / str(photo)
    if not path.is_file() or not ai.available():
        return {}
    mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(path.suffix.lower(), "image/jpeg")
    try:
        got = ai.ask_json(COVER_PROMPT, "What book is this?", image=(path.read_bytes(), mime), timeout=120)
    except Exception as err:
        print("books: could not read the cover:", err)
        return {}
    out = {k: str(got.get(k) or "").strip() for k in ("name", "author", "publisher")}
    year = _year(str(got.get("year") or ""))
    if year:
        out["year"] = year
    return {k: v for k, v in out.items() if v}


LOOKUP_JS = """<script>
(function(){
  var row = document.currentScript.previousElementSibling, form = row.closest('form');
  var btn = row.querySelector('button'), field = row.querySelector('input[name=isbn]');
  function go(){
    var msg = form.querySelector('[data-isbn-msg]');  // the note under the box comes after this script
    if (!field.value.trim()) { field.focus(); return; }
    btn.disabled = true; msg.textContent = 'Looking it up…';
    fetch('/books/lookup?isbn=' + encodeURIComponent(field.value), {credentials: 'same-origin'})
      .then(function(r){ return r.json(); })
      .then(function(d){
        btn.disabled = false;
        if (!d.ok) { msg.textContent = d.error; return; }
        var f = d.fields;
        Object.keys(f).forEach(function(k){
          var el = form.elements[k];
          if (!el || k === 'photo' || el.type === 'file' || el.type === 'hidden') return;
          if (k === 'isbn' || !String(el.value || '').trim() || /^ISBN /.test(el.value)) el.value = f[k];
        });
        if (f.photo) {
          row.querySelector('input[name=cover]').value = f.photo;
          var file = form.querySelector('input[type=file][name=photo]'), img = file && file.parentNode.querySelector('img.thumb');
          if (file && !img) { img = document.createElement('img'); img.className = 'thumb'; img.alt = ''; file.parentNode.insertBefore(img, file); }
          if (img) img.src = '/media/' + f.photo;
        }
        msg.textContent = 'Found: ' + (f.name || '') + (f.author ? ' by ' + f.author : '') + (f.photo ? ', with cover.' : ', no cover online.');
      })
      .catch(function(){ btn.disabled = false; msg.textContent = 'Could not reach the lookup. You can still fill it in by hand.'; });
  }
  btn.addEventListener('click', go);
  field.addEventListener('keydown', function(ev){ if (ev.key === 'Enter') { ev.preventDefault(); go(); } });
})();
</script>"""


def isbn_input(value):
    return (f'<div class="wide isbn-row"><label>ISBN<input id="f-isbn" name="isbn" inputmode="numeric" autocomplete="off" '
            f'placeholder="978..." value="{_e(value)}"></label><button type="button" class="add-row">Look up</button>'
            '<input type="hidden" name="cover" value=""></div>' + LOOKUP_JS
            + '<p class="sub small wide" data-isbn-msg>Type the ISBN and tap Look up: title, author, cover and the rest are filled in. '
            'Only the ISBN is sent, to Open Library, Almedina, IberLibro and a web search.</p>')


def _e(v):
    import html
    return html.escape("" if v is None else str(v))


# ---------- the Books page: a gallery of covers ----------

def _tile(it, wanted):
    from .pages import media_url, cheapest
    from .server import e, eur
    title = it.get("name") or "(untitled)"
    cover = (f'<img src="{media_url(it["photo"])}" alt="" loading="lazy">' if it.get("photo")
             else f'<span class="nocover">{e(title)}</span>')
    sub = " · ".join(e(str(x)) for x in (it.get("author"), it.get("year")) if x)
    extra = ""
    if wanted:
        extra = eur(it["price"]) if it.get("price") is not None else cheapest(it)
    elif it.get("category"):
        extra = e(it["category"])
    got = (f'<form method="post" action="/books/got"><input type="hidden" name="id" value="{it["id"]}">'
           f'<input type="hidden" name="add_budget" value="1"><button class="got" title="Mark as bought and count it in Budget">Got it</button></form>'
           if wanted else "")
    return (f'<li class="book-tile"><a href="/books/{it["id"]}"><div class="cover">{cover}</div>'
            f'<b>{e(title)}</b>{"<small>" + sub + "</small>" if sub else ""}{"<small class=extra>" + extra + "</small>" if extra else ""}</a>{got}</li>')


def books_page(conn, items, q, editing, prefill, inbox_id, msg):
    """Covers in a gallery, Have and Want to buy. The form opens from New book, Find by ISBN or Edit."""
    from .pages import page, header, flash, item_form, del_form, cols
    from .server import e, eur
    from urllib.parse import quote as q_
    find = q.get("isbn", [""])[0].strip()
    form, note = "", msg
    if find:
        isbn = clean_isbn(find)
        mine = [it for it in items if isbn and clean_isbn(it.get("isbn")) == isbn]
        if not isbn:
            note = "That does not look like an ISBN. It is the 10 or 13 digit number by the barcode."
        elif mine:
            note = "You already have this one: " + (mine[0].get("name") or isbn) + "."
            editing = mine[0]
        else:
            problems = []
            found = lookup(isbn, problems)
            prefill = dict(prefill or {}, **found, isbn=isbn)
            note = ("Found it. Check the details, choose Have or Want to buy, and tap Add." if found
                    else "No book found online. Add a photo of the cover and press Save, and the local AI reads the title and author.")
    if editing or prefill or inbox_id or find or q.get("new", [""])[0] == "1":
        pre = dict(prefill or {})
        f = item_form("books", editing, pre, inbox_id)
        if pre.get("photo") and not editing:
            f = f.replace('name="cover" value=""', f'name="cover" value="{e(pre["photo"])}"', 1)
        f = f.replace("</form>", '<a class="ghost wide" href="/books">Cancel</a></form>', 1) if not editing else f
        if editing:
            f += del_form("/books/delete", editing["id"], "book")
        form = f'<div class="book-form">{f}</div>'
    have = sorted((it for it in items if it.get("status") != "want"), key=lambda it: str(it.get("name", "")).lower())
    want = sorted((it for it in items if it.get("status") == "want"), key=lambda it: str(it.get("name", "")).lower())
    # a wanted book without its own price counts at the cheapest place to buy it
    cost = lambda xs: sum(it["price"] if it.get("price") is not None else
                          min([r["price"] for r in it.get("buy") or [] if r.get("price") is not None] or [0]) for it in xs)
    summary = f'<p class="sub">{len(have)} owned, worth {eur(cost(have))} · {len(want)} still to buy, {eur(cost(want))}</p>'
    shelves = ""
    for label, xs, wanted in (("Have", have, False), ("Want to buy", want, True)):
        tiles = "".join(_tile(it, wanted) for it in xs) or '<li class="empty"><small>Nothing here yet.</small></li>'
        shelves += f'<section class="card"><h2>{label} · {len(xs)}</h2><ul class="shelf">{tiles}</ul></section>'
    buttons = ('<div class="book-actions"><form class="isbn-find" method="get" action="/books">'
               f'<input name="isbn" inputmode="numeric" placeholder="ISBN" value="{e(find)}" autocomplete="off" aria-label="ISBN">'
               '<button>Find by ISBN</button></form><a class="btn new-btn" href="/books?new=1">+ New book</a></div>')
    return page("books", "Books", header("Books", buttons) + flash(note) + form + summary + shelves)
