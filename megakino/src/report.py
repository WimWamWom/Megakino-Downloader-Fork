"""CSV result report of a batch run. Rewritten after every change (atomic)."""
from __future__ import annotations

import csv
import os
import threading

COLUMNS = [
    "line", "input", "input_type", "match_status", "match_reason",
    "title", "original_title", "year", "imdb_id", "megakino_id", "url", "voe",
    "download_status", "path", "resolution", "quality", "error",
]

# download_status values (besides those of actions.download)
PENDING = "pending"
NO_UNIQUE_MATCH = "no_unique_match"
NO_VOE_SOURCE = "no_voe_source"
DUPLICATE = "duplicate"
NOT_STARTED = "not_started"


class Report:
    def __init__(self, path: str):
        self.path = path
        self.rows = {}
        self.lock = threading.Lock()
        self._warned = False

    def update(self, line: int, **fields):
        with self.lock:
            row = self.rows.setdefault(line, {column: "" for column in COLUMNS})
            row["line"] = line
            for key, value in fields.items():
                row[key] = "" if value is None else value

    def update_from_match(self, match):
        film = match.film
        self.update(
            match.entry.line_no,
            input=match.entry.raw,
            input_type=match.entry.kind,
            match_status=match.status,
            match_reason=match.reason,
            title=film.title if film else None,
            original_title=film.original_title if film else None,
            year=film.year if film else None,
            imdb_id=film.imdb_id if film else None,
            megakino_id=film.megakino_id if film else None,
            url=film.url if film else None,
            voe=match.voe_check or (("found" if film.voe_url else "no VOE source") if film else None),
        )

    def set_status_where(self, old_values, new_value, error=None):
        with self.lock:
            for row in self.rows.values():
                if row["download_status"] in old_values:
                    row["download_status"] = new_value
                    if error and not row["error"]:
                        row["error"] = error

    def write(self) -> bool:
        with self.lock:
            rows = [self.rows[key] for key in sorted(self.rows)]
            tmp_path = self.path + ".tmp"
            try:
                folder = os.path.dirname(os.path.abspath(self.path))
                os.makedirs(folder, exist_ok=True)
                with open(tmp_path, "w", newline="", encoding="utf-8-sig") as handle:
                    writer = csv.DictWriter(handle, fieldnames=COLUMNS, delimiter=";")
                    writer.writeheader()
                    writer.writerows(rows)
                os.replace(tmp_path, self.path)
                return True
            except OSError as err:
                if not self._warned:
                    print(f"Warning: report could not be written to {self.path} ({err}). "
                          f"Latest data: {tmp_path}")
                    self._warned = True
                return False
