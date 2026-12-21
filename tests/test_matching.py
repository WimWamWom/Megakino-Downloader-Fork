from tests import bootstrap  # noqa: F401
import unittest

from megakino.src.matching import identify, mark_duplicates
from megakino.src.txt_import import parse_line
from tests.fakes import FakeClient, GRINCH_2000, GRINCH_2018, NO_IMDB, BALLERINA_JW, BALLERINA_ASSASSIN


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

    def test_exact_title_other_year_also_offers_similar_title_of_that_year(self):
        match = ident("Ballerina\t2025")
        self.assertEqual(match.status, "ambiguous")                # 2025 film only as similar title
        self.assertEqual({f.megakino_id for f in match.candidates[:2]},     # same-year candidates first
                         {BALLERINA_JW.megakino_id, BALLERINA_ASSASSIN.megakino_id})

    def test_exact_original_title_and_year_beat_exact_title_of_other_year(self):
        client = FakeClient()
        jw = client.films[5001]
        client.films[5001] = type(jw)(**{**jw.__dict__, "original_title": "Ballerina"})
        match = identify(parse_line(1, "Ballerina (2025)"), client)
        self.assertEqual((match.status, match.film.megakino_id), ("unique", 5001))

    def test_similar_titles_from_other_years_only_is_not_found(self):
        client = FakeClient()
        predator_hit = client.search("Predator")
        client.search = lambda *a, **k: predator_hit          # real site returns "Predator" for "Predator 2"
        match = identify(parse_line(1, "Predator 2\t1990"), client)
        self.assertEqual(match.status, "not_found")
        self.assertIn("Predator (1987)", match.reason)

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
