"""Resolution check of a downloaded file with ffprobe."""
from __future__ import annotations

import json
import subprocess
from typing import Optional, Tuple

FULL_HD = "full_hd"
BELOW_1080P = "below_1080p"
UNKNOWN = "unknown"


def probe_resolution(path: str) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """Return ((width, height), None) or (None, error message)."""
    command = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", path,
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        return None, "ffprobe not found (install ffmpeg)"
    except subprocess.TimeoutExpired:
        return None, "ffprobe timed out"
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        return None, "ffprobe failed: " + (lines[-1][:200] if lines else f"exit code {result.returncode}")
    try:
        stream = json.loads(result.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, IndexError, TypeError):
        return None, "no video stream found"
    if width <= 0 or height <= 0:
        return None, "no video stream found"
    return (width, height), None


def classify(resolution: Optional[Tuple[int, int]]) -> str:
    """Full HD = 1920 px wide or 1080 px high.

    Cinema films in 1080p are often cropped (e.g. 1920x800), so the width counts as well.
    """
    if not resolution:
        return UNKNOWN
    width, height = resolution
    return FULL_HD if width >= 1920 or height >= 1080 else BELOW_1080P
