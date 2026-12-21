"""Reading the batch TXT file: one movie per line."""
from __future__ import annotations

import datetime
import re
import unicodedata
from dataclasses import dataclass
from typing import List, Optional

# The site search ignores words with less than 4 characters ("Mad Max", "X-Men", "Dr. No" cannot be searched).
MIN_SEARCH_LENGTH = 4

_MEGAKINO_URL_RE = re.compile(
    r"^https?://[^/\s]*megakino[^/\s]*/(?:\S*?/)?(?:(\d+)-[^/\s]*\.html|index\.php\?\S*?newsid=(\d+))", re.IGNORECASE)
_MEGAKINO_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])megakino[:-]\s*(\d+)(?!\d)", re.IGNORECASE)
_IMDB_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(tt\d{7,10})(?!\d)", re.IGNORECASE)
_IMDB_MALFORMED_RE = re.compile(r"^tt\d+$", re.IGNORECASE)
_UNSUPPORTED_ID_RE = re.compile(
    r"^(tmdb|themoviedb|tvdb|kp|kinopoisk|imdb|megakino|wikidata|id)\s*[:=]\s*\S+$", re.IGNORECASE)
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_YEAR_RE = re.compile(r"^(.*?)\s*\(\s*(\d{4})\s*\)\s*$")
_TAB_YEAR_RE = re.compile(r"^(.*?)\t\s*(\d{4})\s*$")
_ID_TAG_RE = re.compile(r"\[\s*(?:imdbid|megakino)-[^\]]*\]", re.IGNORECASE)


@dataclass
class TxtEntry:
    line_no: int
    raw: str
    kind: str                      # "title" | "imdb" | "megakino_id" | "invalid"
    title: Optional[str] = None    # search title, or a title hint next to an ID
    year: Optional[int] = None
    imdb_id: Optional[str] = None
    megakino_id: Optional[int] = None
    error: Optional[str] = None
    duplicate_of: Optional[int] = None   # line number of the first identical entry

    def key(self):
        if self.kind == "imdb":
            return ("imdb", self.imdb_id)
        if self.kind == "megakino_id":
            return ("megakino", self.megakino_id)
        if self.kind == "title":
            return ("title", normalize_title(self.title), self.year)
        return ("invalid", self.line_no)


def normalize_title(text: Optional[str]) -> str:
    """Case-insensitive comparison form: punctuation removed, whitespace collapsed."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = re.sub(r"[\W_]+", " ", text)
    return " ".join(text.split())


def _split_title_year(text: str):
    match = _TAB_YEAR_RE.match(text.strip(" "))
    if not match:
        match = _YEAR_RE.match(" ".join(text.split()))
    text = " ".join(text.split())
    if match and match.group(1).strip():
        year = int(match.group(2))
        if 1870 <= year <= datetime.date.today().year + 2:
            return " ".join(match.group(1).split()), year
    return text, None


def parse_line(line_no: int, raw: str) -> TxtEntry:
    text = raw.strip()

    url_match = _MEGAKINO_URL_RE.match(text)
    if url_match:
        return TxtEntry(line_no, text, "megakino_id", megakino_id=int(url_match.group(1) or url_match.group(2)))

    imdb_ids = {m.lower() for m in _IMDB_TOKEN_RE.findall(text)}
    mk_ids = {int(m) for m in _MEGAKINO_TOKEN_RE.findall(text)}
    if len(imdb_ids) + len(mk_ids) > 1:
        return TxtEntry(line_no, text, "invalid", error="Several different IDs in one line.")
    if imdb_ids or mk_ids:
        hint = _ID_TAG_RE.sub(" ", text)
        hint = _IMDB_TOKEN_RE.sub(" ", hint)
        hint = _MEGAKINO_TOKEN_RE.sub(" ", hint)
        if _URL_RE.match(hint.strip()):
            hint = ""
        hint_title, hint_year = _split_title_year(hint.strip(" -|,;[]"))
        entry = TxtEntry(line_no, text, "imdb" if imdb_ids else "megakino_id",
                         title=hint_title or None, year=hint_year)
        if imdb_ids:
            entry.imdb_id = imdb_ids.pop()
        else:
            entry.megakino_id = mk_ids.pop()
        return entry

    if _IMDB_MALFORMED_RE.match(text):
        return TxtEntry(line_no, text, "invalid", error="Malformed IMDb ID (expected tt + 7-10 digits).")
    if _UNSUPPORTED_ID_RE.match(text):
        return TxtEntry(line_no, text, "invalid",
                        error="Unsupported ID. Supported: IMDb ID (tt...), megakino:<ID>, Megakino URL.")
    if _URL_RE.match(text):
        return TxtEntry(line_no, text, "invalid", error="Unsupported URL. Supported: Megakino or IMDb URLs.")

    title, year = _split_title_year(text)
    if not any(len(word) >= MIN_SEARCH_LENGTH for word in re.findall(r"[^\W_]+", title)):
        return TxtEntry(line_no, text, "invalid", title=title, year=year,
                        error=f"Title not searchable: the site search ignores words with less than "
                              f"{MIN_SEARCH_LENGTH} characters. Use the IMDb ID instead.")
    return TxtEntry(line_no, text, "title", title=title, year=year)


def read_txt(path: str) -> List[TxtEntry]:
    """Read the TXT file (UTF-8, falls back to Windows-1252). Empty lines are skipped."""
    with open(path, "rb") as handle:
        data = handle.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")

    entries, first_by_key = [], {}
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        entry = parse_line(line_no, raw)
        key = entry.key()
        if key in first_by_key:
            entry.duplicate_of = first_by_key[key]
        else:
            first_by_key[key] = line_no
        entries.append(entry)
    return entries
