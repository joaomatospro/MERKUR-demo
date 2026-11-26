"""Demo data: builds into a throwaway folder, never into data/, and fills every main list."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from merkur import db
from merkur import demo
from merkur import store as S


class DemoTest(unittest.TestCase):
    def test_refuses_real_data_folder(self):
        with mock.patch.object(db, "DATA_DIR", db.ROOT / "data"):
            with self.assertRaises(SystemExit):
                demo.guard()

    def test_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            with mock.patch.object(db, "DATA_DIR", tmp), mock.patch.object(db, "DB_PATH", tmp / "merkur.db"), \
                    mock.patch.object(S, "MEDIA", tmp / "media"):
                path = demo.build()
            conn = sqlite3.connect(path)
            kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM items GROUP BY kind").fetchall())
            for k in ("todo", "groceries", "wishlist", "projects", "mountaineering", "books", "cocktails"):
                self.assertGreater(kinds.get(k, 0), 0, k)
            self.assertEqual([r[0] for r in conn.execute("SELECT username FROM users ORDER BY id")], ["alex", "sam"])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM expeditions").fetchone()[0], 2)
            self.assertGreater(conn.execute("SELECT COUNT(*) FROM spending").fetchone()[0], 10)
            with_photo = [json.loads(d) for (d,) in conn.execute("SELECT data FROM items WHERE kind='books'")]
            self.assertTrue(all((tmp / "media" / b["photo"]).is_file() for b in with_photo))
            conn.close()


if __name__ == "__main__":
    unittest.main()
