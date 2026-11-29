#!/usr/bin/env python3
"""Audio tags: writing them into a file, and the album and title a file name
means under the {Album}_{Track} convention the library compares against.

    AC_Mirage_Escape.mp3      -> album "AC",     title "AC_Mirage_Escape"
    Espresso.mp3              -> no album,       title "Espresso"

Album aliases fold related prefixes into one album: every Assassin's Creed
numbering lands under "AC". album_aliases in Magpie's config.json adds more.
"""

import shutil
import subprocess
from pathlib import Path

DEFAULT_ALBUM_ALIASES = {
    "AC": "AC", "AC2": "AC", "AC3": "AC", "AC4": "AC", "ACB": "AC",
}


def parse_name(stem, aliases=None):
    """Return (album, title) for a filename stem.

    The title is the WHOLE stem. The leading token is a grouping key, not
    something to remove: stripping it turns AC2_FlightOverVenice, AC3_ManInWolfHood
    and AC4_Pirates into titles that no longer say which game they came from,
    and the album is "AC" for all three so the information is gone for good.

    album is None when the name has no underscore — inventing an album from a
    single word is worse than leaving it unset."""
    aliases = DEFAULT_ALBUM_ALIASES if aliases is None else aliases
    if "_" not in stem:
        return None, stem
    prefix, rest = stem.split("_", 1)
    prefix, rest = prefix.strip(), rest.strip()
    if not prefix or not rest:
        return None, stem
    return aliases.get(prefix, prefix), stem


def _run(args, timeout=300):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".m4v"}


def set_tags(path, tags, ffmpeg):
    """Write the given tags ({"artist": "Aespa", "track": 3, ...}), preserving
    everything else. True if rewritten.

    The copy goes to a temp file and replaces the original only on success,
    so a failure never leaves a partial file, and nothing is re-encoded. Audio
    falls back to its audio stream alone because cover art stored as a second
    stream can make a full copy to mp3 fail; a video never does, as that would
    drop its picture."""
    path = Path(path)
    tmp = path.with_name(path.name + ".retagging" + path.suffix)
    meta = [arg for key, value in tags.items() for arg in ("-metadata", f"{key}={value}")]
    attempts = ([["-map", "0", "-c", "copy"]] if path.suffix.lower() in VIDEO_SUFFIXES else
                [["-map", "0", "-c", "copy", "-id3v2_version", "3"], ["-map", "0:a", "-c:a", "copy"]])
    for mapping in attempts:
        r = _run([ffmpeg, "-v", "error", "-y", "-i", str(path), *mapping, *meta, str(tmp)])
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            shutil.move(str(tmp), str(path))
            return True
        tmp.unlink(missing_ok=True)
    return False

