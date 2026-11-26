"""Product links: fill a gear item or a wish from a shop's product page.

Only the page you paste (and its product photos) is fetched. Shops like The North Face block automatic
reading, so there is also a "Send to MERKUR" browser button: it reads the page you already have open in your
own browser and hands MERKUR the name, price and photo links. Everything found is kept on this Mac.
"""
import html
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import parse_qs, urlparse

from . import store as S

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
MAC_CERTS = "/etc/ssl/cert.pem"
PENDING = S.MEDIA.parent / "link-import"  # what the browser button sent, until it is saved; safe to delete
MAX_PHOTOS = 5
GEAR_KINDS = ("mountaineering", "camping", "snow", "gear")
TARGETS = [("mountaineering", "Mountaineering"), ("camping", "Camping"), ("snow", "Snow"), ("gear", "EDC"), ("wishlist", "Wishlist")]
MEDIA_NAME = r"\d{6}-[0-9a-f]{12}\.[a-z0-9]{1,5}"
TNF_PHOTO = "https://assets.thenorthface.com/images/t_img/c_pad,b_white,f_auto,h_1300,w_1110/{0}/{0}.png"
TNF_MISSING = TNF_PHOTO.format("NF0AZZZZQQQ-HERO")  # what their photo server sends for a photo it does not have
BLOCKED_MARKS = ("px-captcha", "Access Denied", "cf-chl", "challenge-platform", "captcha-delivery", "Just a moment...")


class Blocked(Exception):
    pass


def _public(url):
    """Only real web addresses: no links into this Mac or the home network."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def fetch(url, accept="*/*", timeout=12, limit=6_000_000):
    """(bytes, content type, final url). Retries with the Mac's own certificates when Python cannot check the site's."""
    if not _public(url):
        raise ValueError("not a public web address")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept, "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.8"})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as err:
        if "CERTIFICATE_VERIFY_FAILED" not in str(err) or not os.path.exists(MAC_CERTS):
            raise
        r = urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context(cafile=MAC_CERTS))
    with r:
        return r.read(limit), r.headers.get_content_type(), r.geturl()


def clean_url(text):
    """The first web address in what was pasted (share sheets often add the product name before it)."""
    m = re.search(r"https?://[^\s<>\"']+", str(text or ""))
    if m:
        return m.group(0).rstrip(".,);")
    t = str(text or "").strip()
    return "https://" + t if re.fullmatch(r"[\w.-]+\.[a-z]{2,}/\S*", t, re.I) else ""


def shop_name(url):
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("thenorthface.com") or ".thenorthface." in "." + host:
        return "The North Face"
    host = re.sub(r"^(www|shop|store|m)\.", "", host)
    return host.split(".")[0].replace("-", " ").title() if host else ""


# ---------- reading a product page ----------

def _meta(raw, *names):
    for n in names:
        m = re.search(r'<meta[^>]+(?:property|name|itemprop)=["\']' + re.escape(n) + r'["\'][^>]*content=["\']([^"\']*)', raw, re.I) \
            or re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name|itemprop)=["\']' + re.escape(n) + '["\']', raw, re.I)
        if m and m.group(1).strip():
            return html.unescape(m.group(1)).strip()
    return ""


def _types(d):
    t = d.get("@type")
    return t if isinstance(t, list) else [t]


def ld_product(raw):
    """The Product (or ProductGroup) in a page's JSON-LD blocks, or {}."""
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
            if "Product" in _types(d) or "ProductGroup" in _types(d):
                return d
    return {}


def _text(v):
    if isinstance(v, dict):
        v = v.get("name") or v.get("@value") or ""
    if isinstance(v, list):
        v = v[0] if v else ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(str(v or "")))).strip()


def _offer(d):
    """(price, currency) from a JSON-LD product's offers, looking into its variants too."""
    for src in [d] + [v for v in (d.get("hasVariant") or []) if isinstance(v, dict)]:
        offers = src.get("offers")
        offers = offers if isinstance(offers, list) else [offers]
        for o in offers:
            if not isinstance(o, dict):
                continue
            inner = o.get("offers")
            if isinstance(inner, (list, dict)):
                o = (inner if isinstance(inner, list) else [inner])[0] if inner else o
            spec = o.get("priceSpecification")
            spec = (spec[0] if isinstance(spec, list) and spec else spec) or {}
            price = o.get("price") or o.get("lowPrice") or (spec.get("price") if isinstance(spec, dict) else None)
            if price not in (None, ""):
                return str(price), str(o.get("priceCurrency") or (spec.get("priceCurrency") if isinstance(spec, dict) else "") or "")
    return "", ""


def _images(v):
    out = []
    for x in v if isinstance(v, list) else [v]:
        x = x.get("url") or x.get("contentUrl") if isinstance(x, dict) else x
        if isinstance(x, str) and x.strip():
            out.append(x.strip())
    return out


def from_html(raw, url):
    """{name, brand, price, currency, description, ref, images, store, url} from a product page; missing ones are left out."""
    d = ld_product(raw)
    price, currency = _offer(d) if d else ("", "")
    weight = d.get("weight") if d else None
    p = {
        "name": _text(d.get("name")) if d else "",
        "brand": _text(d.get("brand")) if d else "",
        "description": _text(d.get("description")) if d else "",
        "ref": _text(d.get("sku") or d.get("mpn") or d.get("productID") or d.get("productGroupID")) if d else "",
        "price": price or _meta(raw, "product:price:amount", "og:price:amount", "price"),
        "currency": currency or _meta(raw, "product:price:currency", "og:price:currency", "priceCurrency"),
        "images": _images(d.get("image")) if d else [],
        "store": _meta(raw, "og:site_name") or shop_name(url),
        "url": url,
    }
    if isinstance(weight, dict) and str(weight.get("unitCode") or weight.get("unitText") or "").lower() in ("grm", "g", "gram", "grams"):
        p["weight"] = weight.get("value")
    if not p["name"]:
        p["name"] = _meta(raw, "og:title", "twitter:title") or _text((re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S) or [None, ""])[1])
        p["name"] = re.split(r"\s+[|–—]\s+", p["name"])[0].strip()
    if not p["description"]:
        p["description"] = _meta(raw, "og:description", "description")
    p["images"] += [x for x in (_meta(raw, "og:image", "og:image:secure_url", "twitter:image"),) if x]
    return {k: v for k, v in p.items() if v not in ("", None, [])}


def from_tnf_url(url):
    """What a The North Face link says by itself: the name is in the address and the style code ends it (…-NF0A8C9M)."""
    path = urlparse(url).path.rstrip("/")
    m = re.search(r"/([a-z0-9-]+?)-((?:nf|NF)0[a-zA-Z0-9]{5,7})$", path)
    if not m:
        return {}
    code = m.group(2).upper()
    words = []
    for w in m.group(1).split("-"):
        low = w.lower()
        words.append({"mens": "Men's", "womens": "Women's", "kids": "Kids'", "gore": "GORE", "tex": "TEX", "gtx": "GTX",
                      "futurelight": "FUTURELIGHT", "dryvent": "DRYVENT", "ii": "II", "iii": "III"}.get(
            low, low if words and low in ("para", "de", "do", "da", "com", "e", "em", "for", "with", "and", "the") else w.capitalize()))
    name = " ".join(words).replace("GORE TEX", "GORE-TEX")
    color = (parse_qs(urlparse(url).query).get("color") or parse_qs(urlparse(url).query).get("colour") or [""])[0].upper()
    # without a colour in the link, try the blacks most styles come in; missing ones are skipped (see save_photos)
    colors = [color] if re.fullmatch(r"[A-Z0-9]{3}", color) else ["JK3", "4H0", "KX7", "LE4"]
    images = [TNF_PHOTO.format(f"{code}{c}-{view}") for c in colors for view in ("HERO", "BACK")]
    return {"name": name, "brand": "The North Face", "ref": code, "store": "The North Face", "url": url, "images": images}


def read_page(url):
    """The product on the page at `url`. Raises Blocked when the shop answers with a bot check instead of the page."""
    try:
        raw, mime, final = fetch(url, accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
    except urllib.error.HTTPError as err:
        if err.code in (401, 403, 429, 503):
            raise Blocked(f"{shop_name(url) or 'The shop'} answered {err.code}")
        raise
    text = raw.decode("utf-8", "replace")
    if any(m in text[:20000] for m in BLOCKED_MARKS) and not ld_product(text):
        raise Blocked(f"{shop_name(url) or 'The shop'} showed a robot check")
    return from_html(text, final or url)


def lookup(text):
    """(product, note). The note says what could not be read, '' when the page was read fine."""
    url = clean_url(text)
    if not url:
        raise ValueError("That does not look like a link. Copy the address of the product page and paste it here.")
    try:
        p, note = read_page(url), ""
    except Blocked as err:
        p = from_tnf_url(url)
        print("links: could not read", url, "-", err, flush=True)
        note = (f"{err}: it does not let other programs read its pages. "
                + ("Name, product code and photos came from the link itself; the price is missing. " if p else "")
                + "For everything, open the page in your browser and tap Send to MERKUR.")
        p = p or {"url": url, "store": shop_name(url)}
    except Exception as err:
        print("links: could not read", url, "-", err, flush=True)
        p = from_tnf_url(url) or {"url": url, "store": shop_name(url)}
        note = f"Could not open the page ({err}). " + ("Name, code and photos came from the link itself. " if p.get("name") else "")
    p.setdefault("url", url)
    return p, note


# ---------- photos ----------

def save_photos(urls, limit=MAX_PHOTOS):
    """Download up to `limit` different product photos into data/media; returns their names."""
    names, seen, missing, colour = [], set(), None, None
    for u in urls:
        if len(names) >= limit:
            break
        u = html.unescape(str(u or "")).strip()
        if u.startswith("//"):
            u = "https:" + u
        key = re.sub(r"[?#].*$", "", u)
        if not u.startswith(("http://", "https://")) or key in seen:
            continue
        seen.add(key)
        tnf = re.search(r"/(NF0\w+)-[A-Z0-9]+\.png$", u)
        if tnf and colour and tnf.group(1) != colour:
            continue  # one colour is enough
        try:
            data, mime, _ = fetch(u, accept="image/jpeg,image/png,image/webp,image/*;q=0.8", limit=10_000_000)
        except Exception:
            continue
        if u.startswith("https://assets.thenorthface.com/") and missing is None:
            try:
                missing = fetch(TNF_MISSING, accept="image/jpeg,image/png,image/webp,image/*;q=0.8")[0]
            except Exception:
                missing = b""
        if data == missing:
            continue
        if not mime.startswith("image/"):  # some photo servers say application/octet-stream: go by the first bytes
            mime = next((m for sig, m in ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif"))
                         if data.startswith(sig)), "image/webp" if data[8:12] == b"WEBP" else mime)
        if mime.startswith("image/") and len(data) > 3000:  # tiny ones are placeholders or icons
            colour = colour or (tnf and tnf.group(1))
            names.append(S.save_file(data, "product." + mime.split("/")[1].split("+")[0].replace("jpeg", "jpg")))
    return names


# ---------- turning a product into form fields ----------

def _money(price, currency):
    if currency and currency.upper() not in ("EUR", "€"):
        return None
    v = S.parse_money(str(price)) if price not in (None, "") else None
    return v if isinstance(v, (int, float)) and v > 0 else None


def to_fields(kind, p, photos):
    """Form values for a new gear item or wish."""
    price = _money(p.get("price"), p.get("currency"))
    other_money = "" if price is not None or not p.get("price") else f'{p.get("price")} {p.get("currency", "")}'.strip()
    store = (p.get("store") or shop_name(p.get("url", "")))[:60]
    if kind == "wishlist":
        f = {"name": p.get("name", "")[:160], "url": p.get("url", ""), "price": price, "store": store,
             "note": f"Price on the page: {other_money}" if other_money else ""}
    else:
        desc = p.get("description", "")[:2000]
        if other_money:
            desc = (f"Price on the page: {other_money}\n\n" + desc).strip()
        f = {"name": p.get("name", "")[:160], "brand": (p.get("brand") or "")[:60], "price": price, "ref": (p.get("ref") or "")[:60],
             "description": desc, "status": "want", "weight": p.get("weight"),
             "buy": [{"url": p.get("url", ""), "store": store, "price": price}] if p.get("url") else []}
    if photos:
        f["photo"], f["photos"] = photos[0], photos[1:]
    return {k: v for k, v in f.items() if v not in ("", None, [])}


def lookup_json(text, kind):
    """For the Fill in button: {'ok': True, 'fields': {...}, 'note': '...'} or {'ok': False, 'error': '...'}."""
    kind = kind if kind in GEAR_KINDS + ("wishlist",) else "gear"
    try:
        p, note = lookup(text)
    except ValueError as err:
        return {"ok": False, "error": str(err)}
    photos = save_photos(p.get("images") or [])
    fields = to_fields(kind, p, photos)
    if not fields.get("name"):
        return {"ok": False, "error": note or "No product found on that page. You can still fill it in by hand.", "fields": fields}
    return {"ok": True, "fields": fields, "note": note}


def apply_form(fields, form, old):
    """On save: keep the photos the Fill in button (or the browser button) downloaded."""
    names = [n for n in re.split(r"[,\s]+", str(form.get("link_photos") or "")) if re.fullmatch(MEDIA_NAME, n) and (S.MEDIA / n).is_file()]
    if names and not fields.get("photo"):
        fields["photo"] = names.pop(0)
    elif names and fields.get("photo") in names:
        names.remove(fields["photo"])
    extra = list((old or {}).get("photos") or [])
    for n in names:
        if n not in extra and n != fields.get("photo"):
            extra.append(n)
    if extra:
        fields["photos"] = extra[:12]


# ---------- the browser button ----------

BOOKMARKLET = r"""(function(){var M=function(n){var e=document.querySelector('meta[property="'+n+'"],meta[name="'+n+'"],meta[itemprop="'+n+'"]');return e?(e.content||''):''},p=null;
document.querySelectorAll('script[type="application/ld+json"]').forEach(function(s){try{var q=[].concat(JSON.parse(s.textContent));while(q.length&&!p){var x=q.shift();if(!x||typeof x!='object')continue;if(x['@graph'])q=q.concat(x['@graph']);var t=[].concat(x['@type']);if(t.indexOf('Product')>=0||t.indexOf('ProductGroup')>=0)p=x}}catch(e){}});
var o={u:location.href,s:M('og:site_name'),n:M('og:title')||document.title,d:M('og:description')||M('description'),pr:M('product:price:amount')||M('og:price:amount'),c:M('product:price:currency'),i:[]};
if(p){var f=null,V=[p].concat(p.hasVariant||[]);V.forEach(function(v){[].concat(v.offers||[]).forEach(function(x){if(x&&x.offers)x=[].concat(x.offers)[0];if(!f&&x&&(x.price||x.lowPrice))f=x})});
o.n=p.name||o.n;o.d=p.description||o.d;o.b=p.brand?(p.brand.name||p.brand):'';o.r=p.sku||p.mpn||p.productGroupID||'';if(f){o.pr=f.price||f.lowPrice;o.c=f.priceCurrency||o.c}
[].concat(p.image||[]).forEach(function(x){o.i.push(x.url||x.contentUrl||x)})}
if(!o.pr){var e=document.querySelector('[itemprop=price]');if(e)o.pr=e.content||e.textContent}
if(M('og:image'))o.i.push(M('og:image'));
[].forEach.call(document.images,function(m){var s=m.currentSrc||m.src;if(o.i.length<12&&m.naturalWidth>=400&&m.naturalHeight>=300&&/^https:/.test(s)&&o.i.indexOf(s)<0)o.i.push(s)});
o.d=String(o.d||'').slice(0,1500);o.i=o.i.filter(function(x){return typeof x=='string'}).slice(0,12);
location.href='ORIGIN/links/import?d='+encodeURIComponent(JSON.stringify(o))})()"""


def bookmarklet_js():
    return "javascript:" + re.sub(r"\n", "", BOOKMARKLET)


def from_sent(data):
    """The product the browser button sent."""
    d = data if isinstance(data, dict) else {}
    s = lambda k, n=2000: _text(d.get(k))[:n]
    url = clean_url(d.get("u"))
    p = {"url": url, "name": re.split(r"\s+[|–—]\s+", s("n", 300))[0].strip(), "description": s("d"), "brand": s("b", 60),
         "ref": s("r", 60), "price": s("pr", 30), "currency": s("c", 8), "store": s("s", 60) or shop_name(url),
         "images": [str(x) for x in (d.get("i") or []) if isinstance(x, str)][:12]}
    if "thenorthface." in url and not p["images"]:
        p["images"] = from_tnf_url(url).get("images", [])
    return {k: v for k, v in p.items() if v not in ("", None, [])}


def keep_pending(p, photos):
    PENDING.mkdir(parents=True, exist_ok=True)
    old = sorted(PENDING.glob("*.json"), key=lambda f: f.stat().st_mtime)
    for f in old[:-30]:  # keep the last 30
        try:
            os.remove(f)
        except OSError:
            pass
    token = uuid.uuid4().hex[:16]
    (PENDING / f"{token}.json").write_text(json.dumps({"product": p, "photos": photos, "at": time.time()}))
    return token


def pending(token):
    if not re.fullmatch(r"[0-9a-f]{16}", str(token or "")):
        return None
    f = PENDING / f"{token}.json"
    try:
        return json.loads(f.read_text()) if f.is_file() else None
    except ValueError:
        return None


def prefill(kind, token):
    """Form values for /<kind>?link=<token>."""
    got = pending(token)
    if not got or not got.get("product"):
        return None
    f = to_fields(kind, got["product"], got.get("photos") or [])
    if f.get("photos") or f.get("photo"):
        f["link_photos"] = ",".join([f.get("photo", "")] + list(f.get("photos") or []))
    return f


def import_page(raw):
    """What the browser button opens: the product it read, and where to put it."""
    from .pages import header, media_url
    from .server import page
    e = lambda v: html.escape(str(v), quote=True)
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    p = from_sent(data)
    if not p.get("url") and not p.get("name"):
        body = '<section class="card"><p>Nothing came through from that page. Open a product page and tap Send to MERKUR again.</p></section>'
        return page("wishlist", "Add from a shop", header("Add from a shop") + body)
    photos = save_photos(p.get("images") or [])
    token = keep_pending(p, photos)
    price = _money(p.get("price"), p.get("currency"))
    price_text = (f"{price:.2f} €".replace(".", ",") if price is not None
                  else (f'{p.get("price")} {p.get("currency", "")}' if p.get("price") else "No price found"))
    pics = "".join(f'<img class="thumb" src="{media_url(n)}" alt="">' for n in photos)
    buttons = "".join(f'<a class="btn" href="/{k}?link={token}">{label}</a>' for k, label in TARGETS)
    body = (f'<section class="card"><h2>{e(p.get("name") or "Product")}</h2>'
            f'<p class="sub">{e(p.get("store", ""))} · {e(price_text)}{" · code " + e(p["ref"]) if p.get("ref") else ""}</p>'
            f'<div class="link-photos">{pics or "<small>No photos found.</small>"}</div>'
            f'<h2>Add it to</h2><div class="actions">{buttons}</div>'
            '<p class="sub small">You can check everything before it is saved.</p></section>')
    return page("wishlist", "Add from a shop", header("Add from a shop") + body)


# ---------- the box on the gear and wishlist forms ----------

LINK_JS = """<script>
(function(){
  var row = document.currentScript.previousElementSibling, form = row.closest('form'), kind = row.dataset.kind;
  var btn = row.querySelector('button'), field = row.querySelector('input[type=url]'), keep = row.querySelector('input[name=link_photos]');
  var msg = row.querySelector('[data-link-msg]');
  var bm = row.querySelector('a[data-bookmarklet]');
  if (bm) bm.href = bm.getAttribute('data-bookmarklet').replace('ORIGIN', location.origin);
  var copy = row.querySelector('button[data-copy]');
  if (copy) copy.addEventListener('click', function(){
    (navigator.clipboard ? navigator.clipboard.writeText(bm.href) : Promise.reject()).then(function(){ copy.textContent = 'Copied'; },
      function(){ window.prompt('Copy this:', bm.href); });
  });
  function setField(k, v){
    var el = form.elements[k];
    if (!el || el.length && !el.tagName) return;
    if (el.type === 'file' || el.type === 'hidden') return;
    if (k === 'status' || !String(el.value || '').trim()) {
      el.value = (typeof v === 'number' && el.getAttribute('inputmode') === 'decimal') ? v.toFixed(2).replace('.', ',') : v;
      if (el.type === 'range' && el.previousElementSibling) el.previousElementSibling.value = el.value;
    }
  }
  function setBuy(rows){
    var ul = form.querySelector('.buy-rows'); if (!ul || !rows.length) return;
    rows.forEach(function(r){
      var li = [].filter.call(ul.children, function(x){ return !x.querySelector('[name=buy_url]').value.trim(); })[0];
      if (!li) { li = ul.lastElementChild.cloneNode(true); li.querySelectorAll('input').forEach(function(i){ i.value = ''; }); ul.appendChild(li); }
      li.querySelector('[name=buy_url]').value = r.url || '';
      li.querySelector('[name=buy_store]').value = r.store || '';
      li.querySelector('[name=buy_price]').value = r.price != null ? r.price.toFixed(2).replace('.', ',') : '';
    });
  }
  function showPhotos(names){
    keep.value = names.join(',');
    var file = form.querySelector('input[type=file][name=photo]'), box = row.querySelector('.link-photos');
    box.innerHTML = '';
    names.forEach(function(n){ var i = document.createElement('img'); i.className = 'thumb'; i.alt = ''; i.src = '/media/' + n; box.appendChild(i); });
    if (file && !file.parentNode.querySelector('img.thumb') && names.length) {
      var img = document.createElement('img'); img.className = 'thumb'; img.alt = ''; img.src = '/media/' + names[0];
      file.parentNode.insertBefore(img, file);
    }
  }
  function go(){
    if (!field.value.trim()) { field.focus(); return; }
    btn.disabled = true; msg.textContent = 'Opening the page…';
    fetch('/links/lookup?kind=' + kind + '&url=' + encodeURIComponent(field.value), {credentials: 'same-origin'})
      .then(function(r){ return r.json(); })
      .then(function(d){
        btn.disabled = false;
        var f = d.fields || {};
        Object.keys(f).forEach(function(k){ if (k !== 'buy' && k !== 'photo' && k !== 'photos') setField(k, f[k]); });
        if (f.buy) setBuy(f.buy);
        var names = (f.photo ? [f.photo] : []).concat(f.photos || []);
        if (names.length) showPhotos(names);
        if (!d.ok) { msg.textContent = d.error; return; }
        msg.textContent = 'Filled in: ' + f.name + (f.price != null ? ', ' + f.price.toFixed(2).replace('.', ',') + ' €' : '')
          + (names.length ? ', ' + names.length + (names.length > 1 ? ' photos.' : ' photo.') : ', no photos.') + (d.note ? ' ' + d.note : '');
      })
      .catch(function(){ btn.disabled = false; msg.textContent = 'Could not reach the page. You can still fill it in by hand.'; });
  }
  btn.addEventListener('click', go);
  field.addEventListener('keydown', function(ev){ if (ev.key === 'Enter') { ev.preventDefault(); go(); } });
  field.addEventListener('paste', function(){ setTimeout(go, 50); });
  if (keep.value) showPhotos(keep.value.split(','));
})();
</script>"""


def link_input(kind, values=None):
    """The 'From a product link' box at the top of a new gear item or wish."""
    e = lambda v: html.escape(str(v), quote=True)
    values = values or {}
    return (f'<div class="wide link-row" data-kind="{e(kind)}">'
            f'<div class="isbn-row"><label>From a product link<input type="url" inputmode="url" autocomplete="off" '
            'placeholder="Paste a shop link (https://...)"></label>'
            '<button type="button" class="add-row">Fill in</button></div>'
            f'<input type="hidden" name="link_photos" value="{e(values.get("link_photos", ""))}">'
            '<div class="link-photos"></div>'
            '<p class="sub small" data-link-msg>Paste the link and MERKUR fills in name, price, photos and details from the page. '
            'Only that page and its photos are fetched.</p>'
            '<details class="sub small"><summary>The North Face blocks this? Use the Send to MERKUR button</summary>'
            '<p>Some shops, The North Face too, refuse pages to other programs. This button reads the page you already have open in your browser instead.</p>'
            f'<p><a class="btn ghost" data-bookmarklet="{e(bookmarklet_js())}" href="#">Send to MERKUR</a> '
            '<button type="button" class="add-row" data-copy>Copy the button code</button></p>'
            '<p>On the Mac: drag Send to MERKUR to the Safari favourites bar. On the iPhone: tap Copy, bookmark any page, '
            'then edit that bookmark, name it Send to MERKUR and paste the code as its address. On a product page, open your bookmarks and tap it.</p>'
            '</details></div>' + LINK_JS)
