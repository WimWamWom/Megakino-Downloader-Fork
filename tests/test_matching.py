from tests import bootstrap  # noqa: F401
import unittest

from megakino.src.matching import identify, mark_duplicates
from megakino.src.txt_import import parse_line
from tests.fakes import FakeClient, GRINCH_2000, GRINCH_2018, NO_IMDB


def ident(line):
    return identify(parse_line(1, line), FakeClient())


class MatchingTest(unittest.TestCase):
    def test_same_title_different_years_are_two_films(self):
        a, b = ident("Der Grinch (2000)"), ident("Der Grinch (2018)")
        self.assertEqual((a.status, a.film), ("unique", GRINCH_2000))
        self.assertEqual((b.status, b.film), ("unique", GRINCH_2018))

    def test_title_without_year_is_not_guessed(self):
        match = ident("Der Grinch")
        self.assertEqual(match.status, "ambiguous")
        self.assertIsNone(match.film)
        self.assertEqual({f.year for f in match.candidates}, {2000, 2018})

    def test_year_that_does_not_exist_asks(self):
        match = ident("Der Grinch (2005)")
        self.assertEqual(match.status, "ambiguous")
        self.assertIn("year 2005 differs", match.reason)

    def test_similar_titles_ask(self):
        match = ident("Die Eiskönigin")
        self.assertEqual(match.status, "ambiguous")
        self.assertEqual(len(match.candidates), 2)

    def test_original_title(self):
        match = ident("How the Grinch Stole Christmas")
        self.assertEqual((match.status, match.film), ("unique", GRINCH_2000))

    def test_imdb_id_is_verified_on_film_page(self):
        self.assertEqual(ident("tt0170016").film, GRINCH_2000)
        # substring search would also hit tt0170016 - must not be accepted
        self.assertEqual(ident("tt01700").status, "invalid")       # malformed
        self.assertEqual(ident("tt0017001").status, "not_found")    # valid format, not on site

    def test_imdb_search_hit_with_other_id_is_rejected(self):
        client = FakeClient()
        grinch_hit = client.search("Der Grinch (2000)".split(" (")[0])[:1]
        client.search = lambda *a, **k: grinch_hit           # site returns a hit for the wrong film
        self.assertEqual(identify(parse_line(1, "tt1234567"), client).status, "not_found")

    def test_imdb_id_with_contradicting_year_asks(self):
        match = ident("Der Grinch (2018) tt0170016")
        self.assertEqual(match.status, "ambiguous")
        self.assertIn("year in TXT 2018", match.reason)

    def test_megakino_id_and_series(self):
        self.assertEqual(ident("megakino:705").film, GRINCH_2018)
        self.assertEqual(ident("megakino:9999").status, "not_found")
        self.assertEqual(ident("megakino:1425").status, "invalid")       # series
        self.assertEqual(ident("tt0903747").status, "invalid")           # series IMDb ID
        self.assertEqual(ident("Breaking Bad").status, "not_found")

    def test_no_result(self):
        self.assertEqual(ident("Gibt es nicht").status, "not_found")

    def test_film_without_imdb(self):
        match = ident("Ein Film ohne IMDb")
        self.assertEqual((match.status, match.film), ("unique", NO_IMDB))

    def test_network_error_becomes_error_status(self):
        client = FakeClient()
        client.search = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("offline"))
        self.assertEqual(identify(parse_line(1, "Der Grinch"), client).status, "error")

    def test_duplicates(self):
        matches = [ident("Der Grinch (2000)"), ident("tt0170016"), ident("Der Grinch (2018)")]
        mark_duplicates(matches)
        self.assertEqual([m.status for m in matches], ["unique", "duplicate", "unique"])


if __name__ == "__main__":
    unittest.main()
