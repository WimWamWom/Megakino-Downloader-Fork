"""Batch mode: TXT import -> search & identify -> confirm -> parallel download."""
from __future__ import annotations

import datetime
import os
import re
from typing import Callable, List, Optional

from .actions.download import DownloadJob, DownloadResult, download_batch, SUCCESS, ALREADY_EXISTS
from .extractors.voe import voe_get_direct_link
from .matching import (Match, identify, mark_duplicates, AMBIGUOUS, CHOSEN, DUPLICATE, ERROR, INVALID,
                       NOT_FOUND, SKIPPED, UNIQUE)
from .report import Report, PENDING, NO_UNIQUE_MATCH, NO_VOE_SOURCE, NOT_STARTED
from .report import DUPLICATE as DL_DUPLICATE
from .site import Film, SiteClient
from .txt_import import read_txt

MAX_TITLE_LENGTH = 100
_INVALID_CHARS_RE = re.compile(r'[<>"?*\x00-\x1f]')
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def sanitize_name(text: str) -> str:
    """Make a title safe for Windows/Linux/macOS file systems."""
    text = text.replace(":", " -")
    text = re.sub(r"[/\\|]", "-", text)
    text = _INVALID_CHARS_RE.sub("", text)
    text = " ".join(text.split())[:MAX_TITLE_LENGTH].rstrip(" .")
    if text.upper() in _WINDOWS_RESERVED:
        text = "_" + text
    return text or "Unknown"


def folder_name(film: Film) -> str:
    """Jellyfin style: 'Title (Year) [imdbid-tt...]'; without IMDb ID the internal ID is used."""
    name = sanitize_name(film.title)
    if film.year:
        name += f" ({film.year})"
    if film.imdb_id:
        name += f" [imdbid-{film.imdb_id}]"
    else:
        name += f" [megakino-{film.megakino_id}]"
    return name


def default_report_path(txt_path: str) -> str:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{os.path.splitext(txt_path)[0]}-report-{stamp}.xlsx"


def not_found_path(report_path: str) -> str:
    """<name>-report-<stamp>.xlsx -> <name>-not-found-<stamp>.txt"""
    folder, name = os.path.split(os.path.splitext(report_path)[0])
    name = name.replace("-report-", "-not-found-") if "-report-" in name else name + "-not-found"
    return os.path.join(folder, name + ".txt")


def write_not_found(path: str, matches: List[Match]):
    """Original TXT lines of all entries that were skipped - can be used as input file again."""
    with open(path, "w", encoding="utf-8") as handle:
        for match in matches:
            handle.write(match.entry.raw + "\n")


def _short_status(match: Match) -> str:
    if match.film:
        return f"{match.status.upper()}: {match.film.title} ({match.film.year or '?'}) [{match.film.imdb_id or '-'}]"
    if match.status == AMBIGUOUS:
        return f"AMBIGUOUS: {match.reason}"
    return f"{match.status.upper()}: {match.reason}"


def print_overview(matches: List[Match], targets: dict, out=print):
    out("\n" + "=" * 70 + "\nOverview\n" + "=" * 70)
    for match in matches:
        out(f'Line {match.entry.line_no}: "{match.entry.raw}"')
        if match.film:
            out(f"   -> {match.status.upper()} ({match.reason})")
            out(f"      {match.film.label()}")
            if match.voe_check and match.voe_check != "ok":
                out(f"      VOE check: {match.voe_check}")
            target = targets.get(match.entry.line_no)
            if target:
                note = ""
                if os.path.isfile(target):
                    note = "  [file exists - will not be downloaded again]"
                elif os.path.isdir(os.path.dirname(target)):
                    note = "  [folder exists - download continues there]"
                out(f"      folder: {os.path.basename(os.path.dirname(target))}{note}")
        else:
            out(f"   -> {match.status.upper()}: {match.reason}")
            for number, film in enumerate(match.candidates, start=1):
                out(f"      ({number}) {film.label()}")
    out("=" * 70)


def choose_candidate(match: Match, input_fn: Callable[[str], str] = input, out=print) -> Optional[Film]:
    out(f'\nLine {match.entry.line_no}: "{match.entry.raw}" - {match.reason}')
    for number, film in enumerate(match.candidates, start=1):
        out(f"  ({number}) {film.label()}")
        out(f"      {film.url}")
    while True:
        answer = input_fn(f"Which film is meant? 1-{len(match.candidates)} (Enter = skip): ").strip()
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(match.candidates):
            return match.candidates[int(answer) - 1]
        out("Invalid input.")


def ask_parallel(default: int, maximum: int, input_fn=input, out=print) -> int:
    while True:
        answer = input_fn(f"Parallel downloads (1-{maximum}) [{default}]: ").strip()
        if not answer:
            return default
        if answer.isdigit() and 1 <= int(answer) <= maximum:
            return int(answer)
        out(f"Please enter a number between 1 and {maximum}.")


def ask_yes_no(prompt: str, input_fn=input, out=print) -> bool:
    while True:
        answer = input_fn(prompt).strip().lower()
        if answer in ("y", "n"):
            return answer == "y"
        out("Invalid input. Please enter 'y' or 'n'.")


def run_batch(txt_path: str, download_path, parallel: int = 2, max_parallel: int = 5,
              report_path: Optional[str] = None, client=None, input_fn=input,
              resolve: Callable[[str], str] = voe_get_direct_link, downloader=download_batch, out=print) -> int:
    """Run the batch mode. Returns the exit code (0 = everything downloaded)."""
    try:
        entries = read_txt(txt_path)
    except OSError as err:
        out(f"Cannot read TXT file: {err}")
        return 2
    if not entries:
        out("The TXT file contains no entries.")
        return 1

    download_path = str(download_path)
    report = Report(report_path or default_report_path(txt_path))
    client = client or SiteClient()
    matches: List[Match] = []
    targets = {}

    try:
        # ---- Phase A: search and identification (no downloads) ----
        out(f"Phase A: identifying {len(entries)} entries from {txt_path} (no downloads yet)")
        by_line = {}
        for number, entry in enumerate(entries, start=1):
            if entry.duplicate_of:
                match = Match(entry, DUPLICATE, f"identical to line {entry.duplicate_of}",
                              duplicate_of=entry.duplicate_of)
            else:
                match = identify(entry, client)
            by_line[entry.line_no] = match
            matches.append(match)
            report.update_from_match(match)
            report.update(entry.line_no, download_status=PENDING)
            out(f"[{number}/{len(entries)}] line {entry.line_no}: {entry.raw} -> {_short_status(match)}")
        report.write()

        # ---- Phase B: resolve ambiguities, confirm ----
        ambiguous = [m for m in matches if m.status == AMBIGUOUS]
        if ambiguous:
            print_overview(matches, targets, out)
            out(f"\n{len(ambiguous)} entries need your decision.")
            for match in ambiguous:
                film = choose_candidate(match, input_fn, out)
                if film is None:
                    match.status, match.reason = SKIPPED, match.reason + " -> no film chosen"
                    continue
                match.film, match.status = film, CHOSEN
                match.reason += " -> chosen by user"
                report.update_from_match(match)

        for match in matches:
            if match.status == DUPLICATE and match.film is None and by_line[match.duplicate_of].film:
                match.film, match.status = by_line[match.duplicate_of].film, UNIQUE
        mark_duplicates(matches)

        unresolved = [m for m in matches if m.status in (NOT_FOUND, INVALID, ERROR, SKIPPED)]
        unresolved_lines = {m.entry.line_no for m in unresolved}
        missing_file = not_found_path(report.path)
        if unresolved:
            write_not_found(missing_file, unresolved)
            out(f"\n{len(unresolved)} entries could not be identified and are skipped:")
            for match in unresolved:
                out(f"  line {match.entry.line_no}: \"{match.entry.raw}\" -> {match.status}: {match.reason}")
                report.update_from_match(match)
                report.update(match.entry.line_no, download_status=NO_UNIQUE_MATCH, error=match.reason)
            out(f"List for a later search: {missing_file}")

        downloadable = [m for m in matches if m.status in (UNIQUE, CHOSEN)]
        out(f"\nChecking VOE for {len(downloadable)} films ...")
        used_names = set()
        for match in downloadable:
            if not match.film.voe_url:
                match.voe_check = "no VOE source"
            else:
                try:
                    resolve(match.film.voe_url)
                    match.voe_check = "ok"
                except Exception as err:
                    match.voe_check = f"check failed: {err}"
                name = folder_name(match.film)
                if name.casefold() in used_names:
                    name += f" [megakino-{match.film.megakino_id}]"
                used_names.add(name.casefold())
                targets[match.entry.line_no] = os.path.join(download_path, name, name + ".mp4")
            out(f"  line {match.entry.line_no}: {match.film.title} -> VOE {match.voe_check}")
        for match in matches:
            if match.entry.line_no in unresolved_lines:
                continue
            report.update_from_match(match)
            if match.status == DUPLICATE:
                report.update(match.entry.line_no, download_status=DL_DUPLICATE, error=match.reason)
            elif not match.film.voe_url:
                report.update(match.entry.line_no, download_status=NO_VOE_SOURCE)
            else:
                report.update(match.entry.line_no, path=targets[match.entry.line_no])
        report.write()

        print_overview(matches, targets, out)
        jobs = [DownloadJob(m.entry.line_no, f"{m.film.title[:24]} ({m.film.year or '?'})", m.film.voe_url,
                            targets[m.entry.line_no]) for m in downloadable if m.film.voe_url]
        skipped = len(downloadable) - len(jobs)
        if skipped:
            out(f"{skipped} films have no VOE source and will be skipped.")
        if not jobs:
            out("Nothing to download.")
            return 1
        parallel = ask_parallel(parallel, max_parallel, input_fn, out)
        note = f" ({len(unresolved)} entries skipped, see {os.path.basename(missing_file)})" if unresolved else ""
        if not ask_yes_no(f"Download {len(jobs)} films to {download_path}?{note} (y/n): ", input_fn, out):
            report.set_status_where({PENDING}, NOT_STARTED, "not confirmed")
            out("Cancelled - nothing downloaded.")
            return 1

        # ---- Phase C: parallel downloads ----
        out(f"\nDownloading {len(jobs)} films, max. {parallel} at the same time ...")

        def on_result(job: DownloadJob, result: DownloadResult):
            resolution = f"{result.resolution[0]}x{result.resolution[1]}" if result.resolution else ""
            report.update(job.key, download_status=result.status, resolution=resolution,
                          quality=result.quality, error=result.error)
            report.write()

        completed = downloader(jobs, parallel, resolve, on_result)
        rows = [report.rows[job.key] for job in jobs]
        ok = [r for r in rows if r["download_status"] in (SUCCESS, ALREADY_EXISTS)]
        out(f"\nFinished: {len(ok)} of {len(jobs)} films OK, {len(jobs) - len(ok)} not.")
        for row in rows:
            if row["download_status"] not in (SUCCESS, ALREADY_EXISTS):
                out(f"  line {row['line']}: {row['title']} -> {row['download_status']} {row['error']}")
            elif row["quality"] != "full_hd":
                out(f"  line {row['line']}: {row['title']} -> quality {row['quality']} {row['resolution']}")
        if unresolved:
            out(f"  {len(unresolved)} entries not identified, listed in: {missing_file}")
        if not completed:
            return 130
        return 0 if len(ok) == len(jobs) and not skipped and not unresolved else 1
    except KeyboardInterrupt:
        out("\nInterrupted.")
        report.set_status_where({PENDING}, "cancelled", "interrupted")
        return 130
    finally:
        report.write()
        out(f"Report: {report.path}")
