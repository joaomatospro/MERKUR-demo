"""Filling gear and wishes from a product link, run against a real server on a throwaway database with the shops faked."""
import http.client
import json
import re
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from urllib.parse import quote, urlencode

from merkur import auth as A
from merkur import db
from merkur import links as L
from merkur import store as S

SHOP = "https://shop.example/p/tent-mh100"
TNF = "https://www.thenorthface.com/pt-pt/p/homem/x/casaco-nuptse-1996-retro-para-homem-NF0A3C8D"
PAGE = """<html><head><meta property="og:site_name" content="Shop Example"><script type="application/ld+json">
{"@context": "https://schema.org", "@type": "ProductGroup", "name": "Tent MH100", "brand": {"@type": "Brand", "name": "Quechua"},
 "productGroupID": "8492", "image": ["https://shop.example/a.jpg", {"url": "https://shop.example/b.jpg"}],
 "hasVariant": [{"@type": "Product", "offers": {"@type": "Offer", "price": "49.99", "priceCurrency": "EUR"}}],
 "description": "<p>Easy &amp; quick</p>"}</script></head></html>"""
PHOTO = b"\x89PNG" + b"x" * 5000
MISSING = b"RIFF" + b"m" * 4400


def fake_fetch(url, accept="*/*", timeout=12, limit=0):
    if url == SHOP:
        return PAGE.encode(), "text/html", url
    if url.startswith(TNF):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
    if url.startswith("https://shop.example/"):
        return PHOTO + url.encode(), "image/jpeg", url
    if "NF0A3C8DJK3-HERO" in url:
        return PHOTO, "image/webp", url
    if url.startswith("https://assets.thenorthface.com/"):
        return MISSING, "image/webp", url
    raise urllib.error.URLError("offline")


class LinksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.old = (db.DB_PATH, S.MEDIA, L.PENDING, L.fetch)
        db.DB_PATH = Path(cls.tmp) / "merkur.db"
        S.MEDIA, L.PENDING, L.fetch = Path(cls.tmp) / "media", Path(cls.tmp) / "link-import", fake_fetch
        from merkur import pages, server
        conn = db.connect()
        pages.init(conn)
        A.init(conn)
        A.create_user(conn, "alex", "correct horse")
        conn.close()
        cls.srv = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        db.DB_PATH, S.MEDIA, L.PENDING, L.fetch = cls.old

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"localhost:{self.port}"}
        if getattr(self, "cookie", None):
            h["Cookie"] = f"{A.COOKIE}={self.cookie}"
        if body is not None:
            body = urlencode(body, doseq=True)
            h["Content-Type"] = "application/x-www-form-urlencoded"
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read().decode()
        set_cookie = r.getheader("Set-Cookie") or ""
        if set_cookie.startswith(A.COOKIE):
            self.cookie = set_cookie.split(";")[0].split("=", 1)[1]
        return r.status, r.getheader("Location"), data

    def setUp(self):
        self.req("POST", "/login", {"username": "alex", "password": "correct horse"})

    def test_fill_in_and_save(self):
        self.assertIn("From a product link", self.req("GET", "/camping?new=1")[2])
        got = json.loads(self.req("GET", "/links/lookup?kind=camping&url=" + quote("Look at this " + SHOP))[2])
        self.assertTrue(got["ok"], got)
        f = got["fields"]
        self.assertEqual((f["name"], f["brand"], f["price"], f["ref"], f["status"]), ("Tent MH100", "Quechua", 49.99, "8492", "want"))
        self.assertEqual(f["buy"], [{"url": SHOP, "store": "Shop Example", "price": 49.99}])
        self.assertEqual(len(f["photos"]), 1)
        st, loc, _ = self.req("POST", "/camping/save", {"name": f["name"], "status": "want", "price": "49,99",
                                                        "link_photos": ",".join([f["photo"]] + f["photos"])})
        conn = db.connect()
        item = [it for it in S.list_kind(conn, "camping") if it["name"] == "Tent MH100"][0]
        conn.close()
        self.assertEqual((item["photo"], item["photos"]), (f["photo"], f["photos"]))
        self.assertIn("photo-strip", self.req("GET", f"/camping/{item['id']}")[2])
        gallery = self.req("GET", "/camping")[2]
        self.assertIn('class="book-tile gear-tile want"', gallery)
        self.assertIn("49,99 €", gallery)
        self.assertNotIn("From a product link", gallery)  # the form opens from + New item

    def test_north_face_blocked(self):
        got = json.loads(self.req("GET", "/links/lookup?kind=mountaineering&url=" + quote(TNF))[2])
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["fields"]["name"], "Casaco Nuptse 1996 Retro para Homem")
        self.assertEqual(got["fields"]["ref"], "NF0A3C8D")
        self.assertIn("photo", got["fields"])
        self.assertNotIn("photos", got["fields"])  # the missing-photo stand-ins are skipped
        self.assertIn("Send to MERKUR", got["note"])

    def test_browser_button(self):
        sent = {"u": TNF + "?color=JK3", "n": "Casaco Nuptse 1996 Retro para homem | The North Face", "pr": 330, "c": "EUR",
                "b": "The North Face", "r": "NF0A3C8D", "i": ["https://shop.example/c.jpg"]}
        page = self.req("GET", "/links/import?d=" + quote(json.dumps(sent)))[2]
        self.assertIn("330,00 €", page)
        token = re.search(r"/mountaineering\?link=([0-9a-f]{16})", page).group(1)
        form = self.req("GET", f"/mountaineering?link={token}")[2]
        self.assertIn('value="Casaco Nuptse 1996 Retro para homem"', form)
        self.assertIn('value="330,00"', form)
        wish = self.req("GET", f"/wishlist?link={token}")[2]
        self.assertIn(f'value="{TNF}?color=JK3"', wish)


if __name__ == "__main__":
    unittest.main()
