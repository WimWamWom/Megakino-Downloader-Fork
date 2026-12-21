"""Phase A: identify every TXT entry on the website (no downloads)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .search import _relevance_score
from .site import Film, FilmNotFound
from .txt_import import TxtEntry, normalize_title

BATCH_MAX_PAGES = 10      # 20 results per page
MAX_CANDIDATES = 10       # film pages loaded per entry

# match status values
UNIQUE = "unique"
CHOSEN = "chosen"
AMBIGUOUS = "ambiguous"
NOT_FOUND = "not_found"
INVALID = "invalid"
ERROR = "error"
DUPLICATE = "duplicate"
SKIPPED = "skipped"      # ambiguous, no film chosen by the user


@dataclass
class Match:
    entry: TxtEntry
    status: str
    reason: str = ""
    film: Optional[Film] = None
    candidates: List[Film] = field(default_factory=list)
    voe_check: str = ""        # "", "ok", "no VOE source", "error: ..."
    duplicate_of: Optional[int] = None

    @property
    def resolved(self) -> bool:
        return self.status in (UNIQUE, CHOSEN, DUPLICATE) and self.film is not None


def _related(query: str, film: Film) -> bool:
    for name in (film.title, film.original_title):
        norm = normalize_title(name)
        if norm and (query in norm or norm in query):
            return True
    return False


def _hint_conflict(entry: TxtEntry, film: Film) -> Optional[str]:
    """Title/year written next to an ID must not contradict the film page."""
    problems = []
    if entry.year and film.year and entry.year != film.year:
        problems.append(f"year in TXT {entry.year} != site {film.year}")
    if entry.title and not _related(normalize_title(entry.title), film):
        problems.append(f"title in TXT '{entry.title}' != site '{film.title}'")
    return "; ".join(problems) or None


def _single(entry: TxtEntry, film: Film, reason: str) -> Match:
    conflict = _hint_conflict(entry, film)
    if conflict:
        return Match(entry, AMBIGUOUS, f"{reason}, but metadata contradicts: {conflict}", candidates=[film])
    return Match(entry, UNIQUE, reason, film=film)


def _identify_imdb(entry: TxtEntry, client) -> Match:
    hits = client.search(entry.imdb_id, max_pages=1, strict=True)
    # The site search is a substring search, so every hit is verified on its film page.
    films = [client.film(hit.url) for hit in hits[:MAX_CANDIDATES]]
    exact = [f for f in films if f.imdb_id == entry.imdb_id]
    movies = [f for f in exact if not f.is_series]
    if not movies:
        if exact:
            return Match(entry, INVALID, "IMDb ID belongs to a series (only movies are supported).")
        return Match(entry, NOT_FOUND, "IMDb ID not found on the site.")
    if len(movies) > 1:
        return Match(entry, AMBIGUOUS, f"IMDb ID found on {len(movies)} site entries.", candidates=movies)
    return _single(entry, movies[0], "IMDb ID verified on film page")


def _identify_megakino_id(entry: TxtEntry, client) -> Match:
    try:
        film = client.film(entry.megakino_id)
    except FilmNotFound:
        return Match(entry, NOT_FOUND, f"Megakino ID {entry.megakino_id} not found.")
    if film.is_series:
        return Match(entry, INVALID, "Megakino ID belongs to a series (only movies are supported).")
    return _single(entry, film, "Megakino ID")


def _identify_title(entry: TxtEntry, client) -> Match:
    query = normalize_title(entry.title)
    hits = client.search(entry.title, max_pages=BATCH_MAX_PAGES, strict=True)
    film_hits = [h for h in hits if not h.is_series]
    if not film_hits:
        if hits:
            return Match(entry, NOT_FOUND, f"Only series found ({len(hits)} results), no movie.")
        return Match(entry, NOT_FOUND, "No search results.")

    exact_hits = [h for h in film_hits if normalize_title(h.title) == query]
    basis = "title"
    details = None

    def similar_films():
        ranked = sorted(film_hits, key=lambda h: _relevance_score(h.title, entry.title))[:MAX_CANDIDATES]
        return [f for f in (client.film(h.url) for h in ranked) if not f.is_series]

    if exact_hits:
        pool = [f for f in (client.film(h.url) for h in exact_hits[:MAX_CANDIDATES]) if not f.is_series]
    else:
        details = similar_films()
        pool = [f for f in details if normalize_title(f.original_title) == query]
        basis = "original title"

    if pool:
        if entry.year:
            same_year = [f for f in pool if f.year == entry.year]
            if len(same_year) == 1:
                return Match(entry, UNIQUE, f"exact {basis} + year", film=same_year[0])
            if same_year:
                return Match(entry, AMBIGUOUS, f"{len(same_year)} films with same {basis} and year.",
                             candidates=same_year)
            # exact title exists, but not from that year: also offer similar titles from that year
            details = details if details is not None else similar_films()
            orig_same = [f for f in details if f.year == entry.year and normalize_title(f.original_title) == query]
            if len(orig_same) == 1 and orig_same[0] not in pool:
                return Match(entry, UNIQUE, "exact original title + year", film=orig_same[0])
            other = [f for f in details if f.year == entry.year and f not in pool and _related(query, f)]
            years = ", ".join(str(f.year or "?") for f in pool)
            reason = f"Exact {basis} found, but year {entry.year} differs (site: {years})."
            if other:
                reason += f" {len(other)} similar titles from {entry.year}."
            return Match(entry, AMBIGUOUS, reason, candidates=other + pool)
        if len(pool) == 1:
            return Match(entry, UNIQUE, f"exact {basis}", film=pool[0])
        return Match(entry, AMBIGUOUS, f"{len(pool)} films with this {basis}.", candidates=pool)

    if exact_hits:
        return Match(entry, NOT_FOUND, "Exact title only found as a series.")
    related = [f for f in details if _related(query, f)]
    if not related:
        return Match(entry, NOT_FOUND, f"{len(hits)} search results, none matches the title.")
    if entry.year:
        same_year = [f for f in related if f.year in (entry.year, None)]
        if not same_year:
            others = ", ".join(f"{f.title} ({f.year})" for f in related[:3])
            return Match(entry, NOT_FOUND, f"No film from {entry.year}; only similar titles: {others}.")
        related = same_year
    return Match(entry, AMBIGUOUS, f"No exact title match, {len(related)} similar titles.", candidates=related)


def identify(entry: TxtEntry, client) -> Match:
    """Identify one TXT entry. Network errors become status ERROR (never raised)."""
    if entry.kind == "invalid":
        return Match(entry, INVALID, entry.error or "Invalid line.")
    try:
        if entry.kind == "imdb":
            return _identify_imdb(entry, client)
        if entry.kind == "megakino_id":
            return _identify_megakino_id(entry, client)
        return _identify_title(entry, client)
    except Exception as err:  # network errors, unexpected HTML
        return Match(entry, ERROR, f"{type(err).__name__}: {err}")


def film_key(film: Film):
    return ("imdb", film.imdb_id) if film.imdb_id else ("megakino", film.megakino_id)


def mark_duplicates(matches: List[Match]) -> None:
    """Several lines that resolve to the same film are downloaded only once."""
    first = {}
    for match in matches:
        if not match.resolved:
            continue
        key = film_key(match.film)
        if key in first:
            match.status = DUPLICATE
            match.duplicate_of = first[key]
            match.reason = f"same film as line {first[key]}"
        else:
            first[key] = match.entry.line_no
