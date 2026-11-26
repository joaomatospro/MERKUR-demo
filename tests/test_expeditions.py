"""Expeditions: gear picks, pack weights, gaps, GPX and the pages, on a throwaway database."""
import http.client
import json
import re
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from urllib.parse import unquote_plus, urlencode

from merkur import auth as A
from merkur import db
from merkur import expeditions as X
from merkur import store as S

GPX = b"""<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="45.55" lon="7.24"><name>Hut</name><ele>2710</ele></wpt>
<trk><trkseg><trkpt lat="45.59" lon="7.20"><ele>1960</ele></trkpt><trkpt lat="45.57" lon="7.22"><ele>2710</ele></trkpt>
<trkpt lat="45.52" lon="7.27"><ele>4061</ele></trkpt></trkseg></trk></gpx>"""


class GearTest(unittest.TestCase):
    def trip(self):
        return {"id": 1, "people": [{"id": "a", "name": "Rui", "weight": 70}, {"id": "b", "name": "Sara"},
                                    {"id": "c", "name": "Miguel", "own_gear": True}],
                "gear": [{"id": "1", "cat": "Tent", "item": 10, "who": ["Rui", "Sara"], "mode": "shared", "carrier": "Sara"},
                         {"id": "2", "cat": "Sleeping bag", "item": 11, "who": ["Rui", "Sara"], "mode": "each"},
                         {"id": "3", "cat": "Helmet", "item": 12, "who": ["Rui"], "mode": "shared"},
                         {"id": "4", "cat": "Helmet", "item": None, "who": ["Sara"], "mode": "shared"}]}

    items = {10: {"id": 10, "name": "Stormbreak", "status": "want", "price": 260, "weight": 2670},
             11: {"id": 11, "name": "Trail Lite", "status": "have", "qty": 1, "price": 195, "weight": 900},
             12: {"id": 12, "name": "Sirocco", "status": "have", "weight": 160}}

    def test_rows_weights_and_gaps(self):
        t = self.trip()
        rows = X.gear_rows(t, self.items)
        self.assertEqual([r["state"] for r in rows], ["buy", "buy", "have", "missing"])
        self.assertEqual(rows[0]["cost"], 260)
        self.assertEqual(rows[1]["cost"], 195)  # one owned, one more needed
        w = X.pack_weights(t, rows)
        self.assertEqual(w, {"Rui": 900 + 160, "Sara": 2670 + 900, "Miguel": 0})
        gaps = X.gaps(t, rows)
        self.assertIn(("Sara", "Helmet"), gaps)
        self.assertNotIn(("Miguel", "Tent"), gaps)  # brings his own gear
        self.assertEqual(len([g for g in gaps if g == ("Sara", "Helmet")]), 1)

    def test_gpx(self):
        tmp = Path(tempfile.mkdtemp())
        old = S.MEDIA
        S.MEDIA = tmp
        try:
            (tmp / "r.gpx").write_bytes(GPX)
            pts, wpts = X.read_gpx("r.gpx")
        finally:
            S.MEDIA = old
        self.assertEqual(len(pts), 3)
        self.assertEqual(wpts[0][0], "Hut")
        dist, gain, top = X.track_stats(pts)
        self.assertGreater(dist, 8)
        self.assertEqual(gain, 4061 - 1960)
        self.assertEqual(top, 4061)
        self.assertIn("<svg", X.map_svg({"id": 1, "name": "Gran Paradiso"}, pts, wpts))


class ExpeditionServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.old_db, cls.old_media = db.DB_PATH, S.MEDIA
        db.DB_PATH = Path(cls.tmp) / "merkur.db"
        S.MEDIA = Path(cls.tmp) / "media"
        from merkur import pages, server
        conn = db.connect()
        pages.init(conn)
        A.init(conn)
        A.create_user(conn, "alex", "correct horse")
        cls.tent = S.create(conn, "mountaineering", {"name": "Stormbreak", "category": "Tent", "status": "want", "price": 260, "weight": 2670})
        conn.close()
        cls.srv = server.Server(("127.0.0.1", 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        db.DB_PATH, S.MEDIA = cls.old_db, cls.old_media

    def req(self, method, path, body=None, cookie=None, files=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"localhost:{self.port}"}
        if cookie:
            h["Cookie"] = f"{A.COOKIE}={cookie}"
        if files:
            b = uuid.uuid4().hex
            raw = b""
            for k, v in (body or {}).items():
                raw += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, (fn, data) in files:
                raw += f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\n\r\n'.encode() + data + b"\r\n"
            body = raw + f"--{b}--\r\n".encode()
            h["Content-Type"] = "multipart/form-data; boundary=" + b
        elif body is not None:
            body = urlencode(body, doseq=True)
            h["Content-Type"] = "application/x-www-form-urlencoded"
        c.request(method, path, body, h)
        r = c.getresponse()
        data = r.read().decode()
        set_cookie = r.getheader("Set-Cookie") or ""
        tok = set_cookie.split(";")[0].split("=", 1)[1] if set_cookie.startswith(A.COOKIE) else None
        return r.status, r.getheader("Location"), data, tok

    def trip(self, tid):
        conn = db.connect()
        try:
            return X.get_trip(conn, tid)
        finally:
            conn.close()

    def test_flow(self):
        jo = self.req("POST", "/login", {"username": "alex", "password": "correct horse"})[3]
        self.assertIn("Expeditions", self.req("GET", "/expeditions", cookie=jo)[2])
        st, loc, *_ = self.req("POST", "/expeditions/new", {"name": "Gran Paradiso", "altitude": "4061", "start": "2027-07-14",
                                                            "end": "2027-07-20", "status": "planned"}, cookie=jo)
        tid = int(re.search(r"/expeditions/(\d+)", loc).group(1))
        P = lambda a, d, **kw: self.req("POST", "/expeditions/" + a, dict(d, id=tid), cookie=jo, **kw)
        P("person_add", {"name": "Rui", "weight": "70", "fitness": "4"})
        P("person_add", {"name": "Sara", "relation": "Partner"})
        self.assertIn("already in the team", unquote_plus(P("person_add", {"name": "Sara"})[1]))
        P("gear_add", {"cat": "tent", "who": ["Rui", "Sara"], "mode": "shared"})
        t = self.trip(tid)
        self.assertEqual(t["gear"][0]["item"], self.tent)  # the only tent is picked by itself
        self.assertEqual(t["gear"][0]["cat"], "Tent")
        P("camp_add", {"name": "Rifugio Chabod", "kind": "Base camp", "alt": "2710"})
        P("camp_add", {"name": "High camp", "kind": "High camp", "alt": "3300"})
        t = self.trip(tid)
        camp = t["camps"][1]["id"]
        P("photos", {"album": "camp:" + camp}, files=[("photos", ("a.jpg", b"\xff\xd8\xffone")), ("photos", ("b.jpg", b"\xff\xd8\xfftwo"))])
        P("photos", {"album": "summit"}, files=[("photos", ("s.jpg", b"\xff\xd8\xffsum"))])
        t = self.trip(tid)
        self.assertEqual(sum(p["album"] == "camp:" + camp for p in t["photos"]), 2)
        self.assertEqual(t["photo"], [p for p in t["photos"] if p["album"] == "summit"][0]["file"])  # first summit photo becomes the banner
        P("day_add", {"date": "2027-07-17", "stage": "summit", "title": "Summit day", "sleep_alt": "2710", "high_alt": "4061", "camp": camp})
        P("days_fill", {})
        self.assertEqual(len(self.trip(tid)["days"]), 7)
        P("gpx", {}, files=[("gpx", ("route.gpx", GPX))])
        P("budget_add", {"what": "Hut", "amount": "780"})
        P("person_save", {"row": self.trip(tid)["people"][0]["id"], "name": "Alex"})
        self.assertEqual(self.trip(tid)["gear"][0]["who"], ["Alex", "Sara"])  # renaming follows into gear picks
        for tab in ("overview", "team", "gear", "plan", "camps", "map", "budget", "checklist", "journal", "edit"):
            st, _l, page, _t = self.req("GET", f"/expeditions/{tid}?tab={tab}", cookie=jo)
            self.assertEqual(st, 200, tab)
            self.assertIn("Gran Paradiso", page)
        camps = self.req("GET", f"/expeditions/{tid}?tab=camps", cookie=jo)[2]
        self.assertIn("High camp", camps)
        self.assertIn("Rifugio Chabod", camps)
        self.assertIn("Stormbreak", self.req("GET", f"/expeditions/{tid}?tab=gear", cookie=jo)[2])
        self.assertIn("4 061 m", self.req("GET", f"/expeditions/{tid}?tab=map", cookie=jo)[2])
        P("camp_remove", {"row": camp})
        self.assertTrue(all(p["album"] != "camp:" + camp for p in self.trip(tid)["photos"]))
        P("journal", {"status": "summit", "journal": "Made it."})
        listing = self.req("GET", "/expeditions", cookie=jo)[2]
        self.assertIn("Past expeditions", listing)
        P("delete", {})
        self.assertIsNone(self.trip(tid))


if __name__ == "__main__":
    unittest.main()
