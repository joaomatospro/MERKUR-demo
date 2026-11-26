"""Agenda: work hours, the weekly minimum and extra hours, on a throwaway database."""
import http.client
import tempfile
import threading
import unittest
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote_plus, urlencode

from merkur import agenda as G
from merkur import auth as A
from merkur import db


class HoursTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(Path(tempfile.mkdtemp()) / "t.db")
        G.init(self.conn)

    def add(self, day, start=None, end=None, brk=30, kind="work", uid=1):
        self.conn.execute("INSERT INTO work_days(user_id, day, kind, start_at, end_at, break_min) VALUES (?,?,?,?,?,?)",
                          (uid, day, kind, start, end, brk))

    def test_day_hours(self):
        self.add("2026-10-05", "08:40", "18:10")
        self.add("2026-10-06", kind="holiday")
        self.add("2026-10-07", "22:00", "06:30", 0)  # night shift
        d = G.all_days(self.conn, 1)
        self.assertEqual(G.hours(d["2026-10-05"], 40), 9.0)
        self.assertEqual(G.hours(d["2026-10-06"], 40), 8.0)
        self.assertEqual(G.hours(d["2026-10-07"], 40), 8.5)

    def test_running_day_and_break_button(self):
        now = datetime(2026, 10, 12, 10, 0)
        G.clock(self.conn, 1, "in", datetime(2026, 10, 12, 8, 0))
        d = G.all_days(self.conn, 1)
        self.assertEqual(G.hours(d["2026-10-12"], 40, now), 2.0)  # no break taken off before 4 h
        G.clock(self.conn, 1, "break", datetime(2026, 10, 12, 12, 0))
        G.clock(self.conn, 1, "break", datetime(2026, 10, 12, 12, 20))
        G.clock(self.conn, 1, "out", datetime(2026, 10, 12, 16, 20))
        r = G.all_days(self.conn, 1)["2026-10-12"]
        self.assertEqual((r["end_at"], r["break_min"], r["break_timed"]), ("16:20", 20, 1))
        self.assertEqual(G.hours(r, 40), 8.0)
        G.clock(self.conn, 1, "resume", datetime(2026, 10, 12, 16, 30))
        self.assertIsNone(G.all_days(self.conn, 1)["2026-10-12"]["end_at"])

    def test_balance_skips_empty_weeks(self):
        for day in ("2026-09-28", "2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02"):
            self.add(day, "08:00", "17:30")  # 9 h a day: 45 h
        self.add("2026-10-12", "08:00", "12:30", 0)  # last week empty, this week still running
        self.add("2026-10-19", "08:00", "12:00", 0)
        now = datetime(2026, 10, 20, 9, 0)
        weeks = G.week_totals(G.all_days(self.conn, 1), 40, now)
        self.assertEqual(weeks[date(2026, 9, 28)], 45.0)
        run, points, done = G.balance(weeks, 40, G.monday(now.date()))
        self.assertEqual(run, 5.0 + 4.5 - 40)
        self.assertEqual(len(done), 2)

    def test_page_renders(self):
        self.add("2026-10-05", "08:40", "18:10")
        self.add("2026-10-01", "08:40")  # forgot to clock out
        A.init(self.conn)
        A.create_user(self.conn, "sam", "a long password")
        self.conn.commit()
        html = G.agenda_page(self.conn, {"who": ["1"]}, now=datetime(2026, 10, 12, 9, 0))
        self.assertIn("Agenda", html)
        self.assertIn("No end", html)
        self.assertIn("has no time for leaving work", html)


class AgendaServerTest(unittest.TestCase):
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
        cls.ana_id = conn.execute("SELECT id FROM users WHERE username='ana'").fetchone()[0]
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

    def test_flow(self):
        jo = self.req("POST", "/login", {"username": "alex", "password": "correct horse"})[3]
        ana = self.req("POST", "/login", {"username": "ana", "password": "her password 1"})[3]
        page = self.req("GET", "/agenda", cookie=ana)[2]
        self.assertIn('href="/agenda"', page)
        self.assertIn("Started work", page)
        # Ana adds a day; it's hers, Alex sees it when he picks her
        st, loc, *_ = self.req("POST", "/agenda/save", {"who": self.ana_id, "day": "2026-10-05", "start": "08:40",
                                                        "end": "18:10", "break": "30", "kind": "work"}, cookie=ana)
        self.assertIn("Saved", unquote_plus(loc))
        self.assertIn("9,0", self.req("GET", f"/agenda?who={self.ana_id}&m=2026-10", cookie=jo)[2])
        self.assertNotIn("08:40–18:10", self.req("GET", "/agenda?m=2026-10", cookie=jo)[2])
        st, loc, *_ = self.req("POST", "/agenda/save", {"who": self.ana_id, "day": "2026-10-01", "start": "08:40", "end": "",
                                                        "break": "30", "kind": "work"}, cookie=ana)
        self.assertIn("ended too", unquote_plus(loc))
        self.req("POST", "/agenda/clock", {"who": self.ana_id, "action": "in"}, cookie=ana)
        self.assertIn("At work", self.req("GET", "/agenda", cookie=ana)[2])
        self.req("POST", "/agenda/target", {"who": self.ana_id, "hours": "37,5"}, cookie=ana)
        self.assertIn("of 37,5 h", self.req("GET", "/agenda", cookie=ana)[2])


if __name__ == "__main__":
    unittest.main()
