import unittest
from unittest import mock

from merkur import books


class IsbnTest(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(books.clean_isbn("978-0-14-103614-4"), "9780141036144")
        self.assertEqual(books.clean_isbn("0-306-40615-2"), "0306406152")
        self.assertEqual(books.clean_isbn("080442957X"), "080442957X")
        self.assertEqual(books.clean_isbn("9780141036145"), "")
        self.assertEqual(books.clean_isbn("hello"), "")

    def test_open_library(self):
        data = {"ISBN:9780141036144": {"title": "1984", "authors": [{"name": "George Orwell"}],
                                        "publishers": [{"name": "Penguin"}], "publish_date": "2008",
                                        "number_of_pages": 326, "subjects": [{"name": "Dystopias"}],
                                        "cover": {"large": "https://covers/x-L.jpg"}}}
        b = books.from_open_library(data, "9780141036144")
        self.assertEqual((b["name"], b["author"], b["publisher"], b["year"], b["pages"], b["category"]),
                         ("1984", "George Orwell", "Penguin", 2008, 326, "Dystopias"))
        self.assertEqual(books.from_open_library({}, "1"), {})

    def test_abebooks(self):
        ld = {"itemListElement": [{"item": {"name": "Other", "isbn": "9780330349260"}},
                                  {"item": {"name": "Dune", "isbn": "9780441013593", "author": {"name": "Frank Herbert"},
                                            "image": "https://pictures.abebooks.com/isbn/9780441013593-es._SL300_.jpg"}}]}
        raw = '<script type="application/ld+json">' + __import__("json").dumps(ld) + '</script>'
        g = books.from_abebooks(raw, "9780441013593")
        self.assertEqual((g["name"], g["author"]), ("Dune", "Frank Herbert"))
        self.assertTrue(g["cover_url"].startswith("https://pictures.abebooks.com/"))
        self.assertEqual(books.from_abebooks(raw, "9789899796218"), {})

    def test_shop_details_table_and_image_type(self):
        raw = ('<meta property="og:title" content="Livro"><table><tr><th class="col label">ISBN</th><!-- x --><td>9789896879839</td></tr>'
               '<tr><th>Número de páginas</th> <td> 256 </td></tr><tr><th>Ano</th><td>2026</td></tr>'
               '<tr><th>Editora</th><td><a href="#"> Pergaminho </a></td></tr><tr><th>Categorias</th><td>Livros &gt; Auto-Ajuda</td></tr></table>')
        b = books.from_shop_page(raw, "9789896879839")
        self.assertEqual((b["pages"], b["year"], b["publisher"], b["category"]), (256, 2026, "Pergaminho", "Auto-Ajuda"))
        self.assertEqual(books._image_ext(b"\xff\xd8\xff\xe0rest", "binary/octet-stream"), "jpg")
        self.assertEqual(books._image_ext(b"<html>", "text/html"), "")

    def test_fill_saved_with_only_isbn(self):
        with mock.patch.object(books, "lookup", return_value={"name": "1984", "author": "George Orwell"}) as lk:
            f = {"isbn": "978 0141036144", "status": "want"}
            books.fill(f, {}, None)
        lk.assert_called_once_with("9780141036144")
        self.assertEqual((f["isbn"], f["name"], f["author"], f["status"]), ("9780141036144", "1984", "George Orwell", "want"))

    def test_fill_offline_keeps_isbn_as_title(self):
        with mock.patch.object(books, "lookup", return_value={}):
            f = {"isbn": "9780141036144"}
            books.fill(f, {}, None)
        self.assertEqual(f["name"], "ISBN 9780141036144")

    def test_lookup_json_rejects_bad_isbn(self):
        self.assertFalse(books.lookup_json("12345")["ok"])

    def test_fill_retries_a_book_saved_while_offline(self):
        with mock.patch.object(books, "lookup", return_value={"name": "Os Maias"}):
            f = {"isbn": "9789892345581", "name": "ISBN 9789892345581"}
            books.fill(f, {}, {"isbn": "9789892345581"})
        self.assertEqual(f["name"], "Os Maias")

    def test_open_library_search(self):
        b = books.from_open_library_search({"docs": [{"title": "Os Maias", "author_name": ["Eça de Queiroz"], "cover_i": 7}]})
        self.assertEqual((b["name"], b["author"], b["cover_url"]), ("Os Maias", "Eça de Queiroz", "https://covers.openlibrary.org/b/id/7-L.jpg"))

    def test_certificate_fallback(self):
        import urllib.error
        calls = []

        def opener(req, timeout=8, context=None):
            calls.append(context)
            if context is None:
                raise urllib.error.URLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
            raise RuntimeError("second try used the Mac certificates")
        with mock.patch("urllib.request.urlopen", opener), mock.patch("os.path.exists", return_value=True), \
                mock.patch("ssl.create_default_context", return_value="ctx"):
            with self.assertRaises(RuntimeError):
                books.fetch("https://openlibrary.org/x")
        self.assertEqual(calls, [None, "ctx"])
    def test_shop_page(self):
        raw = ('<meta property="og:title" content="Os Maias - Wook"><script type="application/ld+json">'
               '{"@type":"Book","name":"Os Maias","author":{"name":"Eça de Queirós"},"isbn":"9789899796218",'
               '"numberOfPages":"640","image":"//img.wook.pt/c.jpg"}</script>')
        b = books.from_shop_page(raw, "9789899796218")
        self.assertEqual((b["name"], b["author"], b["pages"], b["cover_url"]),
                         ("Os Maias", "Eça de Queirós", 640, "https://img.wook.pt/c.jpg"))
        self.assertEqual(books.from_shop_page(raw, "9780141036144"), {})  # a page about another book does not count

class CoverReadTest(unittest.TestCase):
    def test_cover_fills_name_when_lookup_finds_nothing(self):
        from merkur import books, ai
        import tempfile, pathlib
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "c.jpg").write_bytes(b"x" * 2000)
        saved = (books.S.MEDIA, books.lookup, ai.available, ai.ask_json)
        try:
            books.S.MEDIA = d
            books.lookup = lambda isbn: {}
            ai.available = lambda timeout=1: True
            ai.ask_json = lambda *a, **k: {"name": "Ignorância", "author": "Arménio Miranda", "publisher": "", "year": "2012"}
            fields = {"isbn": "9789899796218", "photo": "c.jpg"}
            books.fill(fields, {}, None)
            self.assertEqual((fields["name"], fields["author"], fields["year"]), ("Ignorância", "Arménio Miranda", 2012))
        finally:
            books.S.MEDIA, books.lookup, ai.available, ai.ask_json = saved


if __name__ == "__main__":
    unittest.main()
