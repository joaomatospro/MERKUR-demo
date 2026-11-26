"""Obsidian sync: notes are written, ticked boxes and new lines come back into MERKUR, MERKUR wins a clash. Throwaway DB + vault."""
import tempfile
import unittest
from pathlib import Path

from merkur import db
from merkur import obsidian as O
from merkur import store as S


class ObsidianSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (db.DB_PATH, O.STATE, O.LOG, O.VAULT)
        db.DB_PATH = self.tmp / "merkur.db"
        O.STATE, O.LOG = self.tmp / "state.json", self.tmp / "sync.log"
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.conn = db.connect()
        from merkur import agenda, auth, pages
        pages.init(self.conn)
        agenda.init(self.conn)
        auth.init(self.conn)
        auth.create_user(self.conn, "alex", "correct horse")
        self.task = S.create(self.conn, "todo", {"title": "Fix bird cage", "done": False})
        self.milk = S.create(self.conn, "groceries", {"name": "Milk", "category": "dairy & eggs", "bought": False})
        self.wish = S.create(self.conn, "wishlist", {"name": "Headlamp", "status": "wanted", "who": "Ana"})
        self.rope = S.create(self.conn, "mountaineering", {"name": "Rope", "status": "want"})
        S.create(self.conn, "projects", {"name": "Vespa PX", "status": "in progress",
                                         "items": [{"group": "Engine", "name": "Head studs", "price": 256, "status": "planned"}]})
        S.create(self.conn, "cocktails", {"title": "Negroni", "ingredients": "30 ml gin\n30 ml Campari", "steps": "Stir\nStrain"})

    def tearDown(self):
        self.conn.close()
        db.DB_PATH, O.STATE, O.LOG, O.VAULT = self.old

    def sync(self):
        return O.sync(self.conn, vault=self.vault)

    def note(self, rel):
        return self.vault / "MERKUR" / rel

    def test_writes_notes(self):
        self.sync()
        todo = self.note("To Do.md").read_text()
        self.assertIn(f"- [ ] Fix bird cage %%m{self.task}%%", todo)
        self.assertIn("## Dairy & eggs", self.note("Groceries.md").read_text())
        self.assertIn("## Ana", self.note("Wishlist.md").read_text())
        proj = self.note("Projects/Vespa PX.md").read_text()
        self.assertIn("Head studs", proj)
        self.assertIn("[[Projects/Vespa/Vespa|Vespa]]", proj)
        self.assertIn("30 ml Campari", self.note("Kitchen/Cocktails/Negroni.md").read_text())
        self.assertIn("[[MERKUR/Kitchen/Bar/Campari|Campari]]", self.note("Kitchen/Cocktails/Negroni.md").read_text())
        self.assertIn("[[MERKUR/Kitchen/Cocktails/Negroni|Negroni]]", self.note("Kitchen/Bar/Campari.md").read_text())
        self.assertIn("[[MERKUR/Kitchen/Cocktails/Negroni|Negroni]]", self.note("Kitchen/Kitchen.md").read_text())
        self.assertTrue(self.note("Agenda/Agenda.md").exists())

    def test_ticks_and_new_lines_come_back(self):
        self.sync()
        p = self.note("To Do.md")
        p.write_text(p.read_text().replace(f"- [ ] Fix bird cage %%m{self.task}%%", f"- [x] Fix bird cage %%m{self.task}%%")
                     + "- [ ] Call the garage\n")
        g = self.note("Groceries.md")
        g.write_text(g.read_text().replace("## Dairy & eggs", "## Dairy & eggs\n- [ ] Butter"))
        r = self.note("Gear/Mountaineering Gear.md")
        r.write_text(r.read_text().replace("- [ ] Rope", "- [x] Rope"))
        self.sync()
        self.assertTrue(S.get(self.conn, self.task)["done"])
        self.assertEqual(S.get(self.conn, self.rope)["status"], "have")
        titles = [t["title"] for t in S.list_kind(self.conn, "todo")]
        self.assertIn("Call the garage", titles)
        butter = [g for g in S.list_kind(self.conn, "groceries") if g["name"] == "Butter"]
        self.assertEqual(butter[0]["category"], "dairy & eggs")
        # the new lines now carry their ids, and a third sync changes nothing
        self.assertRegex(p.read_text(), r"- \[ \] Call the garage %%m\d+%%")
        self.sync()
        self.assertEqual(len(S.list_kind(self.conn, "todo")), 2)

    def test_merkur_wins_a_clash(self):
        self.sync()
        p = self.note("Wishlist.md")
        p.write_text(p.read_text().replace("- [ ] Headlamp", "- [x] Headlamp"))
        S.update(self.conn, self.wish, {"name": "Headlamp", "status": "dropped", "who": "Ana"})
        log = self.sync()
        self.assertEqual(S.get(self.conn, self.wish)["status"], "dropped")
        self.assertTrue(any("conflict" in l for l in log))

    def test_change_in_merkur_reaches_obsidian(self):
        self.sync()
        S.update(self.conn, self.milk, {"name": "Milk", "category": "dairy & eggs", "bought": True})
        self.sync()
        self.assertIn(f"- [x] Milk %%m{self.milk}%%", self.note("Groceries.md").read_text())
        self.assertTrue(S.get(self.conn, self.milk)["bought"])


if __name__ == "__main__":
    unittest.main()
