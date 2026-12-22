"""Test doubles: fake website client, HTML fixtures, fake yt-dlp process."""
import os
import shutil
import threading
import time

from megakino.src.site import Film, FilmNotFound, SearchHit
from megakino.src.txt_import import normalize_title

BASE = "https://megakino.test"


def film(mid, title, year, imdb=None, original=None, voe=True, series=False):
    return Film(url=f"{BASE}/films/{mid}-x.html", title=title, megakino_id=mid, original_title=original,
                year=year, imdb_id=imdb, voe_url=f"https://voe.sx/e/v{mid}" if voe else None, is_series=series)


GRINCH_2000 = film(2099, "Der Grinch", 2000, "tt0170016", "How the Grinch Stole Christmas")
GRINCH_2018 = film(705, "Der Grinch", 2018, "tt2709692", "The Grinch")
FROZEN_2 = film(1101, "Die Eiskönigin 2", 2019, "tt4520988", "Frozen II")
FROZEN_1 = film(1100, "Die Eiskönigin - Völlig unverfroren", 2013, "tt2294629", "Frozen")
NO_IMDB = film(4242, "Ein Film ohne IMDb", 2021, None)
NO_VOE = film(4343, "Film ohne VOE", 2020, "tt7654321", voe=False)
BREAKING_BAD = film(1425, "Breaking Bad - Staffel 1", 2008, "tt0903747", series=True)
BALLERINA_2016 = film(710, "Ballerina", 2016, "tt9000001")
BALLERINA_JW = film(5001, "From the World of John Wick: Ballerina", 2025, "tt9000002")
BALLERINA_ASSASSIN = film(5002, "Ballerina Assassin", 2025, "tt9000004")
PREDATOR = film(4988, "Predator", 1987, "tt9000003")
ALL_FILMS = [GRINCH_2000, GRINCH_2018, FROZEN_2, FROZEN_1, NO_IMDB, NO_VOE, BREAKING_BAD,
             BALLERINA_2016, BALLERINA_JW, BALLERINA_ASSASSIN, PREDATOR]


class FakeClient:
    """Mimics SiteClient: title search by word containment, ID search as substring search."""

    def __init__(self, films=ALL_FILMS):
        self.films = {f.megakino_id: f for f in films}
        self.searches = []

    def search(self, keyword, max_pages=5, strict=False):
        self.searches.append(keyword)
        query = normalize_title(keyword)
        hits = []
        for f in self.films.values():
            haystack = normalize_title(f"{f.title} {f.original_title or ''}")
            if (f.imdb_id and keyword.lower() in f.imdb_id) or all(w in haystack.split() for w in query.split()):
                genres = ["Serien"] if f.is_series else ["Filme"]
                hits.append(SearchHit(f.title, f.url, f.year, genres, f.megakino_id))
        return hits

    def film(self, url_or_id):
        mid = url_or_id if isinstance(url_or_id, int) else int(url_or_id.rsplit("/", 1)[1].split("-")[0])
        if mid not in self.films:
            raise FilmNotFound(str(url_or_id))
        return self.films[mid]


class Inputs:
    """Scripted answers for input()."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt=""):
        self.prompts.append(prompt)
        if not self.answers:
            raise AssertionError(f"unexpected prompt: {prompt}")
        return self.answers.pop(0)


class FakePopen:
    """Stands in for the yt-dlp process. Behaviour is chosen by the (fake) stream link:

    ok:<sample-file>  -> writes progress lines, copies the sample file to the output, exit 0
    fail              -> prints an ERROR line, leaves a .part file, exit 1
    nofile            -> exit 0 but creates no file
    slow:<sample>     -> like ok, but takes 1.5 s (for concurrency/abort tests)
    """
    lock = threading.Lock()
    running = 0
    max_running = 0
    started = []

    @classmethod
    def reset(cls):
        cls.running = cls.max_running = 0
        cls.started = []

    def __init__(self, command, **kwargs):
        self.command = command
        self.link = command[-1]
        self.output = command[command.index("-o") + 1].replace("%%", "%")
        self.terminated = False
        self.returncode = None
        with FakePopen.lock:
            FakePopen.running += 1
            FakePopen.max_running = max(FakePopen.max_running, FakePopen.running)
            FakePopen.started.append(self.link)
        self.stdout = self._lines()

    def _lines(self):
        # generator: the work happens while run_yt_dlp reads stdout (after on_start)
        kind, _, sample = self.link.partition(":")
        os.makedirs(os.path.dirname(self.output), exist_ok=True)     # yt-dlp creates the folder itself
        if kind == "slow":
            end = time.time() + 1.5
            while time.time() < end and not self.terminated:
                time.sleep(0.05)
        if self.terminated:
            open(self.output + ".part", "w").close()
            self.returncode = -15
        elif kind in ("ok", "slow"):
            yield "MKPROGRESS  50.0% of 10.00MiB 1.00MiB/s ETA 00:05\n"
            shutil.copyfile(sample, self.output)
            yield "MKPROGRESS 100.0% of 10.00MiB 1.00MiB/s ETA 00:00\n"
            self.returncode = 0
        elif kind == "fail":
            open(self.output + ".part", "w").close()
            self.returncode = 1
            yield "ERROR: [generic] Unable to download webpage: HTTP Error 403: Forbidden\n"
        else:
            self.returncode = 0

    def wait(self):
        with FakePopen.lock:
            FakePopen.running -= 1
        return self.returncode

    def terminate(self):
        self.terminated = True
