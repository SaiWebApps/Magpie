#!/usr/bin/env python3
"""Writing audio tags into a file."""

import shutil
import subprocess
from pathlib import Path


def _run(args, timeout=300):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".m4v"}


def set_tags(path, tags, ffmpeg):
    """Write the given tags ({"artist": "Aespa", "track": 3, ...}), preserving
    everything else. True if rewritten.

    The copy goes to a temp file and replaces the original only on success,
    so a failure never leaves a partial file, and nothing is re-encoded."""
    path = Path(path)
    tmp = path.with_name(path.name + ".retagging" + path.suffix)
    meta = [arg for key, value in tags.items() for arg in ("-metadata", f"{key}={value}")]
    mapping = ["-map", "0", "-c", "copy"] + ([] if path.suffix.lower() in VIDEO_SUFFIXES else ["-id3v2_version", "3"])
    r = _run([ffmpeg, "-v", "error", "-y", "-i", str(path), *mapping, *meta, str(tmp)])
    if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        shutil.move(str(tmp), str(path))
        return True
    tmp.unlink(missing_ok=True)
    return False
