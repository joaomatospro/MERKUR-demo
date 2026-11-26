import unittest

from merkur import pages


class PartsListTest(unittest.TestCase):
    def test_rows_grouped_with_totals(self):
        it = {"id": 1, "items": [
            {"group": "Audio", "name": "Head unit", "price": 100, "url": "https://www.amazon.es/dp/X", "desc": "Wireless CarPlay", "photo": "a.jpg"},
            {"group": "Audio", "name": "Cable", "qty": 2},
            {"group": "Next up", "name": "Headers", "price": 50, "status": "planned"},
        ]}
        html = pages.parts_list(it)
        self.assertIn("Head unit", html)
        self.assertIn("amazon.es", html)
        self.assertIn('src="/media/a.jpg"', html)
        self.assertIn("2×", html)
        self.assertIn("Planned", html)
        self.assertIn('class="empty"', html)

    def test_no_items_no_card(self):
        self.assertEqual(pages.parts_list({"id": 1}), "")


if __name__ == "__main__":
    unittest.main()
