"""Want-to-buy gear and tech go on the Wishlist as the logged-in person's wish, run against a real server on a throwaway database."""
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import unquote_plus, urlencode

from merkur import auth as A
from merkur import db
from merkur import store as S


class WishlistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.old_db = db.DB_PATH
        db.DB_PATH = Path(cls.tmp) / "merkur.db"
        from merkur import pages, server
        conn = db.connect()
        pages.init(conn)
        A.init(conn)
        A.create_user(conn, "alex", "correct horse")
        A.create_user(conn, "ana", "her password 1")
        conn.close()
        cls.srv = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        db.DB_PATH = cls.old_db

    def req(self, method, path, body=None, cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"localhost:{self.port}"}
        if cookie:
            h["Cookie"] = f"{A.COOKIE}={cookie}"
        if body is not None:
            body = urlencode(body)
            h["Content-Type"] = "application/x-www-form-urlencoded"
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read().decode()
        set_cookie = r.getheader("Set-Cookie") or ""
        tok = set_cookie.split(";")[0].split("=", 1)[1] if set_cookie.startswith(A.COOKIE) else None
        return r.status, r.getheader("Location"), data, tok

    def login(self, name, pw):
        return self.req("POST", "/login", {"username": name, "password": pw})[3]

    def test_gift_ideas(self):
        jo, ana = self.login("alex", "correct horse"), self.login("ana", "her password 1")
        conn = db.connect()
        rope = S.create(conn, "mountaineering", {"name": "Rope 60 m", "status": "want", "price": 180.0,
                                                 "buy": [{"url": "https://shop.example/rope", "store": "Shop", "price": 170.0}]})
        lamp = S.create(conn, "inventory", {"name": "Desk lamp", "status": "want", "type": "regular tech"})
        conn.close()
        self.assertIn("Add to wishlist", self.req("GET", "/mountaineering", cookie=jo)[2])
        self.assertIn('class="book-tile gear-tile want"', self.req("GET", "/inventory", cookie=jo)[2])  # Tech is a gallery, wanted ones on grey
        # Alex adds the rope, Ana the lamp
        st, loc, *_ = self.req("POST", "/mountaineering/wish", {"id": rope, "back": "/mountaineering"}, cookie=jo)
        self.assertIn("Alex", unquote_plus(loc).title())
        self.req("POST", "/inventory/wish", {"id": lamp, "back": "/inventory"}, cookie=ana)
        st, loc, *_ = self.req("POST", "/mountaineering/wish", {"id": rope, "back": "/mountaineering"}, cookie=jo)
        self.assertIn("already", unquote_plus(loc))
        conn = db.connect()
        wishes = {w["name"]: w for w in S.list_kind(conn, "wishlist")}
        conn.close()
        self.assertEqual(len(wishes), 2)
        self.assertEqual((wishes["Rope 60 m"]["who"], wishes["Rope 60 m"]["price"], wishes["Rope 60 m"]["url"]),
                         ("alex", 180.0, "https://shop.example/rope"))
        self.assertEqual((wishes["Desk lamp"]["who"], wishes["Desk lamp"]["category"]), ("ana", "tech"))
        self.assertIn("On wishlist", self.req("GET", "/mountaineering", cookie=jo)[2])
        # each sees the other's wishes, and can filter by person
        page = self.req("GET", "/wishlist?who=ana", cookie=jo)[2]
        self.assertIn("Desk lamp", page)
        self.assertNotIn("Rope 60 m", page)
        self.assertIn("Rope 60 m", self.req("GET", "/wishlist", cookie=ana)[2])
        # editing the wish keeps the link; bought on the wishlist moves the rope to Have
        rid = wishes["Rope 60 m"]["id"]
        self.req("POST", "/wishlist/save", {"id": rid, "name": "Rope 60 m", "status": "wanted", "who": "alex", "desire": "8"}, cookie=jo)
        st, loc, *_ = self.req("POST", "/wishlist/bought", {"id": rid}, cookie=ana)
        self.assertIn("Mountaineering", unquote_plus(loc))
        # Got it on the tech list marks Ana's wish as bought
        self.req("POST", "/inventory/got", {"id": lamp}, cookie=ana)
        conn = db.connect()
        self.assertEqual(S.get(conn, rope)["status"], "have")
        self.assertEqual(S.get(conn, lamp)["status"], "have")
        self.assertEqual(S.get(conn, wishes["Desk lamp"]["id"])["status"], "bought")
        conn.close()


if __name__ == "__main__":
    unittest.main()
