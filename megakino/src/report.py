"""Result report of a batch run as Excel file (.xlsx). Rewritten after every change (atomic)."""
from __future__ import annotations

import os
import threading

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

# (row key, column header) - most important columns first
LAYOUT = [
    ("line", "Line"), ("input", "Input"), ("download_status", "Status"), ("title", "Title"), ("year", "Year"),
    ("imdb_id", "IMDb"), ("quality", "Quality"), ("resolution", "Resolution"), ("error", "Error"),
    ("original_title", "Original title"), ("megakino_id", "Megakino ID"), ("voe", "VOE"), ("path", "Path"),
    ("url", "URL"), ("match_status", "Match"), ("match_reason", "Match reason"), ("input_type", "Input type"),
]
COLUMNS = [key for key, _ in LAYOUT]

_GREEN, _RED, _ORANGE = (PatternFill("solid", fgColor=c) for c in ("C6EFCE", "FFC7CE", "FFEB9C"))
_STATUS_FILL = {"success": _GREEN, "already_exists": _GREEN, "failed": _RED, "cancelled": _RED,
                "no_unique_match": _ORANGE, "no_voe_source": _ORANGE}
_QUALITY_FILL = {"full_hd": _GREEN, "below_1080p": _ORANGE, "unknown": _ORANGE}

# download_status values (besides those of actions.download)
PENDING = "pending"
NO_UNIQUE_MATCH = "no_unique_match"
NO_VOE_SOURCE = "no_voe_source"
DUPLICATE = "duplicate"
NOT_STARTED = "not_started"


class Report:
    def __init__(self, path: str):
        self.path = path if path.lower().endswith(".xlsx") else os.path.splitext(path)[0] + ".xlsx"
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

    def _workbook(self, rows) -> Workbook:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Report"
        sheet.append([header for _, header in LAYOUT])
        for row in rows:
            values = []
            for key in COLUMNS:
                value = row[key]
                if isinstance(value, str):
                    value = ILLEGAL_CHARACTERS_RE.sub("", value.replace("\t", "   "))   # tabs are invisible in Excel
                    value = int(value) if key in ("line", "year", "megakino_id") and value.isdigit() else value
                values.append(value)
            sheet.append(values)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        status_col, quality_col, url_col = (COLUMNS.index(k) + 1 for k in ("download_status", "quality", "url"))
        for cells in sheet.iter_rows(min_row=2):
            for cell in cells:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"          # text, never a formula
            status, quality, url = cells[status_col - 1], cells[quality_col - 1], cells[url_col - 1]
            if status.value in _STATUS_FILL:
                status.fill = _STATUS_FILL[status.value]
            if quality.value in _QUALITY_FILL:
                quality.fill = _QUALITY_FILL[quality.value]
            if url.value:
                url.hyperlink = url.value
                url.style = "Hyperlink"
        for index, (key, header) in enumerate(LAYOUT, start=1):
            longest = max([len(header)] + [len(str(row[key])) for row in rows])
            sheet.column_dimensions[get_column_letter(index)].width = min(max(longest + 2, 6), 60)
        return workbook

    def write(self) -> bool:
        with self.lock:
            rows = [self.rows[key] for key in sorted(self.rows)]
            tmp_path = os.path.splitext(self.path)[0] + "-tmp.xlsx"
            try:
                folder = os.path.dirname(os.path.abspath(self.path))
                os.makedirs(folder, exist_ok=True)
                self._workbook(rows).save(tmp_path)
                os.replace(tmp_path, self.path)
                return True
            except OSError as err:
                if not self._warned:
                    print(f"Warning: report could not be written to {self.path} ({err}). "
                          f"Latest data: {tmp_path}")
                    self._warned = True
                return False
