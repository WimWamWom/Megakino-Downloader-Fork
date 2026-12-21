"""Access to the Megakino website: search results and film pages.

All parsing is based on the HTML structure of the site (DLE engine,
"popcornie-dark" template):

* search result: ``a.poster`` -> ``h3.poster__title``, ``.poster__subtitle li``
  (1st li: "Country, ..., YEAR", 2nd li: "Filme / Genre / ..." or "... / Serien")
* film page: ``h1[itemprop=name]``, ``.pmovie__original-title``,
  ``.pmovie__year a[href*=release_date]``, IMDb ID in the ``onclick`` of the
  "IMDB" link (``navigator.clipboard.writeText('tt...')``),
  VOE player in ``iframe#film_main[data-src]``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

from .common import BASE_URL

MAX_PAGES = 5
_ONCLICK_IMDB_RE = re.compile(r"writeText\(\s*'\s*(tt\d{7,10})\s*'\s*\)", re.IGNORECASE)
_URL_ID_RE = re.compile(r"/(\d+)-[^/]*\.html")
_COMPLAINT_ID_RE = re.compile(r"AddComplaint\('(\d+)'")
_YEAR_END_RE = re.compile(r"((?:18|19|20)\d{2})(?:-\d{2}-\d{2})?\s*$")
_YEAR_START_RE = re.compile(r"^((?:18|19|20)\d{2})(?:-\d{2}-\d{2})?$")


class FilmNotFound(Exception):
    """Raised when a film page does not exist (HTTP 404)."""


@dataclass
class SearchHit:
    title: str
    url: str
    year: Optional[int] = None
    genres: List[str] = field(default_factory=list)
    megakino_id: Optional[int] = None

    @property
    def is_series(self) -> bool:
        return "Serien" in self.genres


@dataclass
class Film:
    url: str
    title: str
    megakino_id: Optional[int] = None
    original_title: Optional[str] = None
    year: Optional[int] = None
    imdb_id: Optional[str] = None
    voe_url: Optional[str] = None
    is_series: bool = False

    def label(self) -> str:
        text = self.title + (f" ({self.year})" if self.year else "")
        if self.original_title and self.original_title != self.title:
            text += f" | orig: {self.original_title}"
        text += f" | IMDb: {self.imdb_id or '-'} | ID: {self.megakino_id or '-'}"
        text += " | VOE: " + ("yes" if self.voe_url else "no")
        return text


def megakino_id_from_url(url: str) -> Optional[int]:
    match = _URL_ID_RE.search(url or "")
    return int(match.group(1)) if match else None


def parse_search_hits(soup: BeautifulSoup, base_url: str = BASE_URL) -> List[SearchHit]:
    hits = []
    for link in soup.find_all('a', class_='poster'):
        title = link.find('h3', class_='poster__title')
        if not title or not link.get('href'):
            continue
        items = [li.get_text(" ", strip=True) for li in link.select('.poster__subtitle li')]
        year = None
        if items:
            year_match = _YEAR_END_RE.search(items[0])
            year = int(year_match.group(1)) if year_match else None
        genres = [g.strip() for g in items[1].split('/')] if len(items) > 1 else []
        href = link['href']
        url = href if href.startswith('http') else base_url + href
        hits.append(SearchHit(title.get_text(strip=True), url, year, genres, megakino_id_from_url(href)))
    return hits


def extract_voe_url(soup: BeautifulSoup) -> Optional[str]:
    main = soup.find('iframe', id='film_main')
    candidates = [main] if main else []
    candidates += soup.find_all('iframe')
    for iframe in candidates:
        for attr in ('data-src', 'src'):
            value = iframe.get(attr) or ""
            if "voe." in value:
                return value
    return None


def parse_film_page(soup: BeautifulSoup, url: str) -> Film:
    h1 = soup.find('h1', attrs={'itemprop': 'name'}) or soup.find('h1')
    if h1:
        title = h1.get_text(strip=True)
    else:
        og_title = soup.find('meta', property='og:title')
        title = og_title['content'].strip() if og_title and og_title.get('content') else ""

    original = soup.select_one('.pmovie__original-title')
    original_title = original.get_text(strip=True) if original else ""

    year = None
    year_link = soup.select_one('.pmovie__year a[href*="release_date"]')
    year_match = _YEAR_START_RE.match(year_link.get_text(strip=True)) if year_link else None
    if year_match:  # "2000" or "2009-08-26"
        year = int(year_match.group(1))

    imdb_id = None
    for anchor in soup.find_all('a', onclick=True):
        match = _ONCLICK_IMDB_RE.search(anchor['onclick'])
        if match and "imdb" in (anchor.get('title', '') + anchor.get_text()).lower():
            imdb_id = match.group(1).lower()
            break

    megakino_id = megakino_id_from_url(url)
    if megakino_id is None:
        og_url = soup.find('meta', property='og:url')
        megakino_id = megakino_id_from_url(og_url['content']) if og_url and og_url.get('content') else None
    if megakino_id is None:
        match = _COMPLAINT_ID_RE.search(str(soup))
        megakino_id = int(match.group(1)) if match else None

    genres = soup.select_one('.pmovie__genres')
    genre_list = [g.strip() for g in genres.get_text().split('/')] if genres else []
    is_series = bool(soup.select_one('.pmovie__series-select')) or "Serien" in genre_list

    return Film(url=url, title=title, megakino_id=megakino_id, original_title=original_title or None,
                year=year, imdb_id=imdb_id, voe_url=extract_voe_url(soup), is_series=is_series)


class SiteClient:
    """Small wrapper around one requests session; film pages are cached."""

    def __init__(self, base_url: str = BASE_URL, session: Optional[requests.Session] = None):
        self.base_url = base_url
        self.session = session or requests.Session()
        self._token_done = False
        self._films = {}

    def _ensure_token(self):
        if not self._token_done:
            self.session.get(f"{self.base_url}/index.php?yg=token", timeout=15)
            self._token_done = True

    def search(self, keyword: str, max_pages: int = MAX_PAGES, strict: bool = False) -> List[SearchHit]:
        """Search the site. ``search_start`` is the 1-based page number.

        strict=False: a failing page ends the search (previous behaviour).
        strict=True: every request error is raised.
        """
        self._ensure_token()
        hits, seen = [], set()
        for page in range(1, max_pages + 1):
            url = (
                f"{self.base_url}/index.php?do=search&subaction=search"
                f"&search_start={page}&full_search=0"
                f"&result_from={(page - 1) * 20 + 1}&story={quote_plus(keyword)}"
            )
            try:
                response = self.session.get(url, timeout=15)
                response.raise_for_status()
            except requests.RequestException:
                if strict:
                    raise
                break
            page_hits = [h for h in parse_search_hits(BeautifulSoup(response.content, 'html.parser'), self.base_url)
                         if h.url not in seen]
            if not page_hits:
                break
            seen.update(h.url for h in page_hits)
            hits.extend(page_hits)
        return hits

    def film(self, url_or_id) -> Film:
        """Load a film page by URL or internal Megakino ID (``index.php?newsid=ID``)."""
        if isinstance(url_or_id, int):
            megakino_id, url = url_or_id, f"{self.base_url}/index.php?newsid={url_or_id}"
        else:
            url = url_or_id
            megakino_id = megakino_id_from_url(url)
        if megakino_id is not None and megakino_id in self._films:
            return self._films[megakino_id]
        self._ensure_token()
        response = self.session.get(url, timeout=15)
        if response.status_code == 404:
            raise FilmNotFound(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')
        film = parse_film_page(soup, url)
        if not film.title:
            raise FilmNotFound(url)
        og_url = soup.find('meta', property='og:url')
        if "newsid=" in url and og_url and og_url.get('content', '').startswith('/'):
            film.url = self.base_url + og_url['content']
        if film.megakino_id is None:
            film.megakino_id = megakino_id
        if film.megakino_id is not None:
            self._films[film.megakino_id] = film
        return film
