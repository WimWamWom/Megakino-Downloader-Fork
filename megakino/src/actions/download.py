from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from megakino.src.parser import args
from megakino.src.common import USER_AGENT
from megakino.src.actions.quality import probe_resolution, classify

SUCCESS = "success"
FAILED = "failed"
ALREADY_EXISTS = "already_exists"
CANCELLED = "cancelled"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PROGRESS_MARK = "MKPROGRESS "


def _yt_dlp_output(path):
    # -o is an output template: a literal "%" must be written as "%%"
    return path.replace("%", "%%")


def download(direct_links, titles, path=None):
    download_path = path if path is not None else args.path
    total = len(direct_links)
    failed = []
    for counter, (link, title) in enumerate(zip(direct_links, titles), start=1):
        print(f"\nDownloading {title} ({counter}/{total})")
        output_file = os.path.join(download_path, title, f"{title}.mp4")
        progress_template = (
            f"[download] {title} ({counter}/{total})"
            " %(progress._percent_str)s of %(progress._total_bytes_estimate_str)s"
            " at %(progress._speed_str)s ETA %(progress._eta_str)s"
            " (frag %(progress.fragment_index)s/%(progress.fragment_count)s)"
        )
        command = [
            "yt-dlp",
            "--fragment-retries", "infinite",
            "--concurrent-fragments", "4",
            "--user-agent", USER_AGENT,
            "-o", _yt_dlp_output(output_file),
            "--quiet",
            "--no-warnings",
            "--progress",
            "--progress-template", progress_template,
            link,
        ]
        try:
            returncode = subprocess.run(command).returncode
        except OSError as err:
            returncode, err_text = None, str(err)
        else:
            err_text = f"yt-dlp exit code {returncode}"
        if returncode != 0 or not os.path.isfile(output_file):
            failed.append(title)
            print(f"\nFailed: {title} ({err_text})")
    if failed:
        print(f"\n{len(failed)} of {total} downloads failed: {', '.join(failed)}")


# ---------------------------------------------------------------- batch mode

@dataclass
class DownloadJob:
    key: int                # TXT line number
    label: str              # short name for the progress line
    voe_url: str
    output_file: str


@dataclass
class DownloadResult:
    status: str
    error: str = ""
    resolution: Optional[Tuple[int, int]] = None
    quality: str = ""


class ProgressBoard:
    """One status line (redrawn with \\r) plus normal lines for events."""

    def __init__(self, total: int, stream=None):
        self.stream = stream or sys.stdout
        self.total = total
        self.done = 0
        self.failed = 0
        self.active = {}
        self.lock = threading.Lock()
        self.tty = hasattr(self.stream, "isatty") and self.stream.isatty()
        self._last_draw = 0.0

    def _status_line(self) -> str:
        parts = [f"[{self.done}/{self.total} done, {self.failed} failed, {len(self.active)} running]"]
        parts += [f"{label} {text}" for label, text in self.active.values()]
        width = shutil.get_terminal_size((100, 20)).columns - 1
        return " | ".join(parts)[:width].ljust(width)

    def _draw(self):
        if self.tty:
            self.stream.write("\r" + self._status_line())
            self.stream.flush()
            self._last_draw = time.monotonic()

    def event(self, message: str):
        with self.lock:
            if self.tty:
                width = shutil.get_terminal_size((100, 20)).columns - 1
                self.stream.write("\r" + " " * width + "\r")
            self.stream.write(message + "\n")
            self._draw()

    def start(self, key, label):
        with self.lock:
            self.active[key] = (label, "starting")
            self._draw()

    def update(self, key, text):
        with self.lock:
            if key in self.active:
                self.active[key] = (self.active[key][0], text)
            if time.monotonic() - self._last_draw >= 0.5:
                self._draw()

    def finish(self, key, ok: bool):
        with self.lock:
            self.active.pop(key, None)
            self.done += 1
            self.failed += 0 if ok else 1

    def close(self):
        if self.tty:
            self.event("")


def run_yt_dlp(link: str, output_file: str, on_progress: Callable[[str], None] = None,
               on_start: Callable[[subprocess.Popen], None] = None) -> Tuple[int, List[str]]:
    """Run yt-dlp and return (exit code, last output lines). Progress goes to on_progress."""
    command = [
        "yt-dlp",
        "--fragment-retries", "infinite",
        "--concurrent-fragments", "4",
        "--user-agent", USER_AGENT,
        "-o", _yt_dlp_output(output_file),
        "--quiet",
        "--no-warnings",
        "--progress",
        "--newline",
        "--progress-template",
        "download:" + _PROGRESS_MARK + "%(progress._percent_str)s of %(progress._total_bytes_estimate_str)s"
                                       " %(progress._speed_str)s ETA %(progress._eta_str)s",
        link,
    ]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    if on_start:
        on_start(proc)
    last_lines = deque(maxlen=5)
    for line in proc.stdout:
        line = _ANSI_RE.sub("", line).strip()
        if line.startswith(_PROGRESS_MARK):
            if on_progress:
                on_progress(" ".join(line[len(_PROGRESS_MARK):].split()))
        elif line:
            last_lines.append(line)
    return proc.wait(), list(last_lines)


def _partial_files(output_file: str) -> List[str]:
    folder, name = os.path.split(output_file)
    if not os.path.isdir(folder):
        return []
    return [f for f in os.listdir(folder) if f.startswith(name) and f != name]


def _check_quality(output_file: str, result: DownloadResult) -> DownloadResult:
    resolution, error = probe_resolution(output_file)
    result.resolution = resolution
    result.quality = classify(resolution)
    if error:
        result.error = (result.error + "; " if result.error else "") + error
    return result


def download_batch(jobs: List[DownloadJob], parallel: int, resolve: Callable[[str], str],
                   on_result: Callable[[DownloadJob, DownloadResult], None],
                   board: Optional[ProgressBoard] = None) -> bool:
    """Download jobs with at most `parallel` simultaneous downloads.

    Every job is independent: errors are caught per job and passed to on_result.
    Returns False if the run was interrupted with Ctrl+C (KeyboardInterrupt).
    """
    board = board or ProgressBoard(len(jobs))
    cancel = threading.Event()
    running = {}
    running_lock = threading.Lock()

    def process(job: DownloadJob) -> DownloadResult:
        if cancel.is_set():
            return DownloadResult(CANCELLED, "not started")
        if os.path.isfile(job.output_file) and os.path.getsize(job.output_file) > 0 \
                and not _partial_files(job.output_file):
            board.event(f"Exists, not downloaded again: {job.output_file}")
            return _check_quality(job.output_file, DownloadResult(ALREADY_EXISTS))
        board.start(job.key, job.label)
        try:
            link = resolve(job.voe_url)
        except Exception as err:
            return DownloadResult(FAILED, f"VOE: {err}")
        os.makedirs(os.path.dirname(job.output_file), exist_ok=True)

        def register(proc):
            with running_lock:
                running[job.key] = proc

        try:
            returncode, last_lines = run_yt_dlp(link, job.output_file,
                                                on_progress=lambda text: board.update(job.key, text),
                                                on_start=register)
        except OSError as err:
            return DownloadResult(FAILED, f"yt-dlp could not be started: {err}")
        finally:
            with running_lock:
                running.pop(job.key, None)
        partial = _partial_files(job.output_file)
        partial_note = f" (partial files kept for resume: {', '.join(partial)})" if partial else ""
        if cancel.is_set():
            return DownloadResult(CANCELLED, "interrupted" + partial_note)
        if returncode != 0:
            detail = last_lines[-1] if last_lines else ""
            return DownloadResult(FAILED, f"yt-dlp exit code {returncode}: {detail}{partial_note}".strip())
        if not os.path.isfile(job.output_file) or os.path.getsize(job.output_file) == 0:
            return DownloadResult(FAILED, "yt-dlp finished, but the output file is missing or empty" + partial_note)
        return _check_quality(job.output_file, DownloadResult(SUCCESS))

    def safe_process(job):
        try:
            return process(job)
        except Exception as err:
            return DownloadResult(FAILED, f"{type(err).__name__}: {err}")

    def report(job, result):
        board.finish(job.key, result.status in (SUCCESS, ALREADY_EXISTS))
        text = result.status.upper()
        if result.resolution:
            text += f" {result.resolution[0]}x{result.resolution[1]} ({result.quality})"
        elif result.quality:
            text += f" (resolution {result.quality})"
        if result.error:
            text += f" - {result.error}"
        board.event(f"{text}: {job.label}")
        on_result(job, result)

    interrupted = False
    executor = ThreadPoolExecutor(max_workers=parallel)
    futures = {executor.submit(safe_process, job): job for job in jobs}
    pending = set(futures)
    try:
        while pending:
            done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in done:
                report(futures[future], future.result())
    except KeyboardInterrupt:
        interrupted = True
        cancel.set()
        board.event("Interrupted - stopping running downloads ...")
        with running_lock:
            for proc in running.values():
                proc.terminate()
        for future in pending:
            future.cancel()
        for future in pending:
            if future.cancelled():
                report(futures[future], DownloadResult(CANCELLED, "not started"))
            else:
                report(futures[future], future.result())
    finally:
        executor.shutdown(wait=True)
        board.close()
    return not interrupted
