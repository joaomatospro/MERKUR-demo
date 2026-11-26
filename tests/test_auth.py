"""Login, devices and Face ID / Touch ID, run against a real server on a throwaway database."""
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

from merkur import auth as A
from merkur import db
from merkur import passkey as K

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
except ImportError:  # not on a plain Mac; the passkey test is skipped there
    ec = None


def cbor(v):
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        return head(3, len(v.encode())) + v.encode()
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


class AuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.old_db = db.DB_PATH
        db.DB_PATH = Path(cls.tmp) / "merkur.db"
        from merkur import pages, server
        conn = db.connect()
        pages.init(conn)
        A.init(conn)
        K.init(conn)
        conn.close()
        cls.srv = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        db.DB_PATH = cls.old_db

    def req(self, method, path, body=None, cookie=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"localhost:{self.port}"}
        if cookie:
            h["Cookie"] = f"{A.COOKIE}={cookie}"
        if isinstance(body, dict):
            body = urlencode(body)
            h["Content-Type"] = "application/x-www-form-urlencoded"
        h.update(headers or {})
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read().decode()
        set_cookie = r.getheader("Set-Cookie") or ""
        tok = set_cookie.split(";")[0].split("=", 1)[1] if set_cookie.startswith(A.COOKIE) else None
        return r.status, r.getheader("Location"), data, tok

    def test_flow(self):
        # nothing opens before a login exists
        st, loc, _, _ = self.req("GET", "/budget")
        self.assertEqual((st, loc), (303, "/setup"))
        st, loc, _, _ = self.req("GET", "/media/x.jpg")
        self.assertEqual(st, 303)
        # create it
        st, _, body, _ = self.req("POST", "/setup", {"username": "alex", "password": "short", "password2": "short"})
        self.assertIn("10 characters", body)
        st, loc, _, tok = self.req("POST", "/setup", {"username": "alex", "password": "correct horse", "password2": "correct horse"})
        self.assertEqual(st, 303)
        self.assertTrue(tok)
        self.assertEqual(self.req("GET", "/budget", cookie=tok)[0], 200)
        self.assertEqual(self.req("GET", "/account", cookie=tok)[0], 200)
        # a second setup is refused
        st, loc, _, t2 = self.req("POST", "/setup", {"username": "evil", "password": "0123456789", "password2": "0123456789"})
        self.assertEqual((loc, t2), ("/login", None))
        # logged out: sent to the login page, and back to the page afterwards
        st, loc, _, _ = self.req("GET", "/budget?month=2026-10")
        self.assertEqual(loc, "/login?next=%2Fbudget%3Fmonth%3D2026-10")
        st, loc, _, phone = self.req("POST", "/login", {"username": "Alex", "password": "correct horse", "remember": "1", "next": "/budget"},
                                     headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/604.1"})
        self.assertEqual((st, loc), (303, "/budget"))
        st, loc, _, _ = self.req("POST", "/login", {"username": "alex", "password": "correct horse", "next": "//evil.com"})
        self.assertEqual(loc, "/")
        # devices page lists the iPhone; log out every other device
        self.assertIn("iPhone · Safari", self.req("GET", "/account", cookie=tok)[2])
        self.req("POST", "/account/logout-others", {}, cookie=tok)
        self.assertEqual(self.req("GET", "/budget", cookie=phone)[0], 303)
        self.assertEqual(self.req("GET", "/budget", cookie=tok)[0], 200)
        # posts from another website are refused
        st, *_ = self.req("POST", "/budget/bill", {"name": "x", "amount": "1"}, cookie=tok, headers={"Origin": "http://evil.com"})
        self.assertEqual(st, 403)
        # five wrong passwords lock this address
        for _ in range(5):
            st, _, body, _ = self.req("POST", "/login", {"username": "alex", "password": "nope"})
        self.assertIn("Too many wrong tries", body)
        st, _, body, t = self.req("POST", "/login", {"username": "alex", "password": "correct horse"})
        self.assertEqual((st, t), (401, None))
        conn = db.connect()
        conn.execute("DELETE FROM login_failures")
        conn.commit()
        conn.close()
        # details and recovery codes
        self.req("POST", "/account/profile", {"full_name": "Alex", "email": "j@example.com", "phone": "+49 1"}, cookie=tok)
        self.assertIn("j@example.com", self.req("GET", "/account", cookie=tok)[2])
        import re
        page = self.req("POST", "/account/recovery", {}, cookie=tok)[2]
        codes = re.findall(r"<code>([a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4})</code>", page)
        self.assertEqual(len(codes), 10)
        st, _, body, _ = self.req("POST", "/recover", {"username": "alex", "code": "aaaa-bbbb-cccc", "password": "new password 1", "password2": "new password 1"})
        self.assertEqual(st, 401)
        st, loc, _, t3 = self.req("POST", "/recover", {"username": "alex", "code": codes[0].upper(), "password": "new password 1", "password2": "new password 1"})
        self.assertEqual(st, 303)
        self.assertEqual(self.req("GET", "/budget", cookie=tok)[0], 303)  # old session logged out
        tok = t3
        st, *_ = self.req("POST", "/recover", {"username": "alex", "code": codes[0], "password": "new password 2", "password2": "new password 2"})
        self.assertEqual(st, 401)  # each code works once
        self.assertIn("9 of 10", self.req("GET", "/account", cookie=tok)[2])
        conn = db.connect()
        conn.execute("DELETE FROM login_failures")
        conn.commit()
        conn.close()
        # a second person: same data, own login; only the owner manages people
        st, loc, *_ = self.req("POST", "/account/people/add", {"username": "ana", "password": "her password 1"}, cookie=tok)
        self.assertIn("ana+can+now", loc.replace("%20", "+"))
        st, loc, _, ana = self.req("POST", "/login", {"username": "ana", "password": "her password 1"})
        self.assertEqual(st, 303)
        self.req("POST", "/budget/bill", {"name": "Rent", "amount": "700", "month": "2026-10"}, cookie=ana)
        self.assertIn("Rent", self.req("GET", "/budget?month=2026-10", cookie=tok)[2])
        page = self.req("GET", "/account", cookie=ana)[2]
        self.assertNotIn("Add a person", page)
        self.assertIn("Add a person", self.req("GET", "/account", cookie=tok)[2])
        self.assertEqual(self.req("POST", "/account/people/add", {"username": "x", "password": "0123456789ab"}, cookie=ana)[0], 403)
        conn = db.connect()
        ana_id = conn.execute("SELECT id FROM users WHERE username='ana'").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM users WHERE role='owner'").fetchone()["id"]
        conn.close()
        self.req("POST", "/account/people/remove", {"id": str(owner_id)}, cookie=tok)  # the owner can't be removed
        self.assertEqual(self.req("GET", "/budget", cookie=tok)[0], 200)
        self.req("POST", "/account/people/remove", {"id": str(ana_id)}, cookie=tok)
        self.assertEqual(self.req("GET", "/budget", cookie=ana)[0], 303)
        if ec:
            self.passkeys(tok)
        # logging out ends the session
        self.req("POST", "/logout", {}, cookie=tok)
        self.assertEqual(self.req("GET", "/budget", cookie=tok)[0], 303)

    def passkeys(self, tok):
        host = f"localhost:{self.port}"
        origin = f"http://{host}"
        key = ec.generate_private_key(ec.SECP256R1())
        pn = key.public_key().public_numbers()
        rp_hash = hashlib.sha256(b"localhost").digest()
        jh = {"Content-Type": "application/json"}

        def post(path, obj, cookie=None):
            st, _, body, t = self.req("POST", path, json.dumps(obj), cookie=cookie, host=host, headers=jh)
            return st, json.loads(body) if body.startswith("{") else body, t

        st, o, _ = post("/passkey/register/options", {}, tok)
        self.assertEqual((st, o["rp"]["id"]), (200, "localhost"))
        cd = json.dumps({"type": "webauthn.create", "challenge": o["challenge"], "origin": origin}).encode()
        cred = b"credential-123"
        cose = cbor({1: 2, 3: -7, -1: 1, -2: pn.x.to_bytes(32, "big"), -3: pn.y.to_bytes(32, "big")})
        ad = rp_hash + bytes([0x45]) + (0).to_bytes(4, "big") + b"\0" * 16 + len(cred).to_bytes(2, "big") + cred + cose
        att = cbor({"fmt": "none", "attStmt": {}, "authData": ad})
        st, r, _ = post("/passkey/register", {"clientData": K.b64u(cd), "attestation": K.b64u(att)}, tok)
        self.assertEqual(st, 200, r)

        def login(origin=origin, count=1, tamper=False):
            st, o, _ = post("/passkey/login/options", {})
            cd = json.dumps({"type": "webauthn.get", "challenge": o["challenge"], "origin": origin}).encode()
            ad = rp_hash + bytes([0x05]) + count.to_bytes(4, "big")
            sig = key.sign(ad + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
            if tamper:
                ad = rp_hash + bytes([0x05]) + (count + 1).to_bytes(4, "big")
            return post("/passkey/login", {"id": o["id"], "credId": K.b64u(cred), "clientData": K.b64u(cd),
                                           "authData": K.b64u(ad), "sig": K.b64u(sig), "next": "/inbox"})

        st, r, t = login()
        self.assertEqual((st, r.get("next")), (200, "/inbox"), r)
        self.assertEqual(self.req("GET", "/budget", cookie=t, host=host)[0], 200)
        self.assertEqual(login(count=1)[0], 400)            # replayed counter
        self.assertEqual(login(count=5, tamper=True)[0], 400)  # changed data
        self.assertEqual(login(origin="http://evil.com", count=6)[0], 400)
        # passkeys don't work on a bare IP address, and the Mac's 127.0.0.1 moves to localhost
        st, *_ = self.req("POST", "/passkey/login/options", "{}", headers=jh, host=f"100.64.0.1:{self.port}")
        self.assertEqual(st, 400)
        st, loc, *_ = self.req("GET", "/budget?month=2026-10", host=f"127.0.0.1:{self.port}")
        self.assertEqual(loc, f"http://localhost:{self.port}/budget?month=2026-10")


if __name__ == "__main__":
    unittest.main()
