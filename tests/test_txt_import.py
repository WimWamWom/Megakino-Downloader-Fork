from tests import bootstrap  # noqa: F401
import os
import tempfile
import unittest

from megakino.src.txt_import import parse_line, read_txt


class TxtImportTest(unittest.TestCase):
    def write(self, content, encoding="utf-8"):
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding=encoding)
        handle.write(content)
        handle.close()
        self.addCleanup(os.remove, handle.name)
        return handle.name

    def test_example_file_order_empty_lines_and_duplicates(self):
        path = self.write("Der Grinch\nDer Grinch (2000)\n\n   \nDer Grinch (2018)\ntt0170016\ntt2709692\nDER GRINCH\n")
        entries = read_txt(path)
        self.assertEqual([e.line_no for e in entries], [1, 2, 5, 6, 7, 8])
        self.assertEqual([e.kind for e in entries], ["title", "title", "title", "imdb", "imdb", "title"])
        self.assertEqual((entries[1].title, entries[1].year), ("Der Grinch", 2000))
        self.assertEqual((entries[2].title, entries[2].year), ("Der Grinch", 2018))
        self.assertIsNone(entries[0].year)
        self.assertEqual(entries[3].imdb_id, "tt0170016")
        self.assertEqual(entries[5].duplicate_of, 1)       # same title, case-insensitive
        self.assertIsNone(entries[1].duplicate_of)          # same title, other year -> not a duplicate

    def test_id_formats(self):
        cases = {
            "tt0170016": ("imdb", "tt0170016", None),
            "TT2709692": ("imdb", "tt2709692", None),
            "https://www.imdb.com/title/tt0170016/": ("imdb", "tt0170016", None),
            "Der Grinch (2000) [imdbid-tt0170016]": ("imdb", "tt0170016", None),
            "tt30827810": ("imdb", "tt30827810", None),
            "megakino:2099": ("megakino_id", None, 2099),
            "https://megakino33.com/films/2099-der-grinch.html": ("megakino_id", None, 2099),
            "https://megakino99.net/index.php?newsid=705": ("megakino_id", None, 705),
            "Der Grinch (2000) [megakino-2099]": ("megakino_id", None, 2099),
        }
        for line, (kind, imdb, mid) in cases.items():
            entry = parse_line(1, line)
            self.assertEqual((entry.kind, entry.imdb_id, entry.megakino_id), (kind, imdb, mid), line)

    def test_id_with_title_hint(self):
        entry = parse_line(3, "Der Grinch (2000) [imdbid-tt0170016]")
        self.assertEqual((entry.title, entry.year), ("Der Grinch", 2000))

    def test_ids_are_never_titles_and_unsupported_ids_are_reported(self):
        for line in ["tmdb:8871", "kp:12345", "imdb:12345", "tt123", "https://www.themoviedb.org/movie/8871",
                     "tt0170016 tt2709692"]:
            entry = parse_line(4, line)
            self.assertEqual(entry.kind, "invalid", line)
            self.assertTrue(entry.error, line)

    def test_numbers_are_titles_and_short_titles_are_rejected(self):
        self.assertEqual(parse_line(1, "1917").kind, "title")
        self.assertEqual(parse_line(1, "Blade Runner 2049").title, "Blade Runner 2049")
        self.assertIsNone(parse_line(1, "Blade Runner 2049").year)
        short = parse_line(2, "It (2017)")
        self.assertEqual(short.kind, "invalid")
        self.assertIn("IMDb", short.error)
        for line in ["Mad Max (1979)", "X-Men\t2000", "Dr. No", "The Nun II"]:
            self.assertEqual(parse_line(3, line).kind, "invalid", line)
        for line in ["Thor", "Iron Man 3", "Mad Max: Fury Road", "Prey"]:
            self.assertEqual(parse_line(3, line).kind, "title", line)

    def test_tab_separated_year(self):
        path = self.write("Thor\t2011\r\nThor: The Dark World\t2013\r\nBlade Runner 2049\r\nX2\t2003\r\n")
        entries = read_txt(path)
        self.assertEqual([(e.title, e.year) for e in entries[:3]],
                         [("Thor", 2011), ("Thor: The Dark World", 2013), ("Blade Runner 2049", None)])
        self.assertEqual(entries[3].kind, "invalid")      # "X2" is too short for the site search

    def test_windows_encoding_fallback(self):
        path = self.write("Die Eiskönigin\n", encoding="cp1252")
        self.assertEqual(read_txt(path)[0].title, "Die Eiskönigin")


if __name__ == "__main__":
    unittest.main()
