import unittest

from merkur import pages


class AlbumsTest(unittest.TestCase):
    def it(self):
        return {"id": 5, "albums": ["Suspension", "ECU", "Suspension", ""],
                "gallery": ["a.jpg", {"file": "b.jpg", "stage": "works", "album": "Suspension"}],
                "items": [{"name": "Coilovers", "album": "Suspension"}]}

    def test_albums_render(self):
        html = pages.project_albums(self.it())
        self.assertIn('id="album-suspension"', html)
        self.assertIn("Work albums · 2", html)
        self.assertIn("1 photo<", html)
        self.assertIn("Coilovers", html)
        self.assertIn('name="album" value="ECU"', html)

    def test_stage_gallery_leaves_out_album_photos(self):
        html = pages.project_gallery(self.it())
        self.assertIn("a.jpg", html)
        self.assertNotIn("b.jpg", html)

    def test_parts_row_links_album(self):
        html = pages.parts_list(self.it())
        self.assertIn('href="#album-suspension">Photos · 1', html)


if __name__ == "__main__":
    unittest.main()


class SubAlbumsTest(unittest.TestCase):
    def test_sub_albums_and_videos(self):
        it = {"id": 7, "albums": ["Audio", "Audio / Head Unit"],
              "gallery": [{"file": "a.jpg", "album": "Audio"}, {"file": "v.mov", "album": "Audio / Head Unit"}],
              "items": [{"name": "Alpine", "album": "Audio"}]}
        html = pages.project_albums(it)
        self.assertIn("Work albums · 1", html)
        self.assertIn('id="album-audio-head-unit"', html)
        self.assertIn("1 photo · 1 video", html)
        self.assertIn("<video", html)
        self.assertIn('name="parent" value="Audio"', html)
        self.assertIn('href="#album-audio">Photos · 2', pages.parts_list(it))
