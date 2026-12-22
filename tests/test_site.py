from tests import bootstrap  # noqa: F401
import unittest

from bs4 import BeautifulSoup

from megakino.src.common import get_title
from megakino.src.site import parse_film_page, parse_search_hits

SEARCH_HTML = """
<a class="poster grid-item" href="/films/2099-der-grinch.html"><h3 class="poster__title ws-nowrap">Der Grinch</h3>
 <ul class="poster__subtitle ws-nowrap"><li>Germany, United, 2000</li><li>Filme / Comedy / Family</li></ul></a>
<a class="poster grid-item" href="/crime/4692-the-penguin-staffel-1.html"><h3 class="poster__title">The Penguin - Staffel 1</h3>
 <ul class="poster__subtitle"><li>Ireland, United,</li><li>Crime / Drama / Serien</li></ul></a>
"""

FILM_HTML = """
<meta property="og:title" content="Der Grinch"><meta property="og:url" content="/films/2099-der-grinch.html">
<header><h1 itemprop="name">Der Grinch</h1>
<div class="pmovie__original-title" itemprop="alternativeHeadline"> How the Grinch Stole Christmas</div>
<div class="pmovie__year"><span>Germany</span>, <span itemprop="dateCreated"><a href="/xfsearch/release_date/2000/">2000</a></span>, 104 min</div>
<div class="pmovie__genres" itemprop="genre">Filme / Comedy / Family / Fantasy</div>
<div class="pmovie__complaint"><a href="javascript:AddComplaint('2099', 'news')">Fehler gefunden?</a>
<span><a href="javascript:void(0)" onclick="navigator.clipboard.writeText('tt0170016'); return false;" title="IMDb ID">IMDB</a></span></div>
</header>
<iframe id="film_main" data-src="https://voe.sx/e/lcpxaoyl9c55"></iframe>
<iframe src="https://watch.gxplayer.xyz/watch?v=54IRKBC0"></iframe>
"""


class SiteParsingTest(unittest.TestCase):
    def test_search_hits(self):
        hits = parse_search_hits(BeautifulSoup(SEARCH_HTML, "html.parser"), "https://megakino.test")
        self.assertEqual(hits[0].title, "Der Grinch")
        self.assertEqual(hits[0].year, 2000)
        self.assertEqual(hits[0].megakino_id, 2099)
        self.assertEqual(hits[0].url, "https://megakino.test/films/2099-der-grinch.html")
        self.assertFalse(hits[0].is_series)
        self.assertIsNone(hits[1].year)
        self.assertTrue(hits[1].is_series)

    def test_film_page(self):
        film = parse_film_page(BeautifulSoup(FILM_HTML, "html.parser"), "https://megakino.test/index.php?newsid=2099")
        self.assertEqual(film.title, "Der Grinch")
        self.assertEqual(film.original_title, "How the Grinch Stole Christmas")
        self.assertEqual(film.year, 2000)
        self.assertEqual(film.imdb_id, "tt0170016")
        self.assertEqual(film.megakino_id, 2099)
        self.assertEqual(film.voe_url, "https://voe.sx/e/lcpxaoyl9c55")
        self.assertFalse(film.is_series)

    def test_year_given_as_full_date(self):
        html = FILM_HTML.replace("release_date/2000/\">2000<", "release_date/2009-08-26/\">2009-08-26<")
        self.assertEqual(parse_film_page(BeautifulSoup(html, "html.parser"), "https://megakino.test/x").year, 2009)

    def test_interactive_movie_name_is_jellyfin_folder_name(self):
        grinch_2000 = get_title(BeautifulSoup(FILM_HTML, "html.parser"))
        self.assertEqual(grinch_2000, {"Der Grinch (2000) [imdbid-tt0170016]": "https://voe.sx/e/lcpxaoyl9c55"})
        html_2018 = (FILM_HTML.replace("2000", "2018").replace("tt0170016", "tt2709692")
                     .replace("Der Grinch</h1>", "Der Grinch: Neu</h1>"))
        self.assertEqual(list(get_title(BeautifulSoup(html_2018, "html.parser"))),
                         ["Der Grinch - Neu (2018) [imdbid-tt2709692]"])       # no ":" in Windows folder names

    def test_film_page_without_imdb_and_voe(self):
        html = FILM_HTML.replace("writeText('tt0170016')", "writeText('')").replace("voe.sx", "other.host")
        film = parse_film_page(BeautifulSoup(html, "html.parser"), "https://megakino.test/films/2099-x.html")
        self.assertIsNone(film.imdb_id)
        self.assertIsNone(film.voe_url)


if __name__ == "__main__":
    unittest.main()
