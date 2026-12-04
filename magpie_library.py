#!/usr/bin/env python3
"""The song index.

Every audio and video file in the library folders is one entry in a beets
library database, added where it is: no autotagging, copying, moving or tag
writes. Videos are listed but never paired with iBroadcast, which holds music.
Each song carries Magpie's own fields next to what beets reads from the file:

    magpie_folder  the library folder the file is in
    md5, size      the file's checksum and byte count, for pairing
    ib_track_id    the iBroadcast track the file is paired with, 0 if none
    pair_state     "paired" or "unpaired"
    missing        1 when the file is no longer on disk, else 0
    waveform       the song's loudness in WAVE_BARS bars ("12,40,…", 0–100)
    waveform_md5   the md5 the waveform was read from; another md5 means read it again
    source_url     the YouTube video the song was downloaded from, "" if none

Pairing joins each file to its iBroadcast track once, by checksum first, then
title and exact size, then title alone, then a looser title match that must
be the only candidate on both sides, each track paired to one file at most.
After that the track id is the identity, so a renamed or retagged file
stays paired.

beets, watchdog and send2trash are optional: without them the server runs
without the song index and reports the library as unavailable.
"""

import array
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import magpie_paths

AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma", ".aiff"}
VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".m4v"}
MEDIA_SUFFIXES = AUDIO_SUFFIXES | VIDEO_SUFFIXES

YOUTUBE_HOSTS = {"www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}

# A deleted song's file waits in this hidden folder of its library folder,
# on the same drive, until Undo puts it back or HOLD_DAYS pass and it goes
# to the Trash. The scan skips folders whose names start with a dot.
HOLD_FOLDER = ".magpie-deleted"
HOLD_DAYS = 30

# What happens in iBroadcast when a song is deleted: deleted for good now
# (Undo uploads it again), moved to iBroadcast's trash (Undo restores it),
# or left alone until HOLD_DAYS pass.
DELETE_WHEN = ("now", "trash", "later")


def youtube_link(text):
    """The watch link of the YouTube video a link opens, or ""."""
    if not isinstance(text, str):
        return ""
    parts = urllib.parse.urlsplit(text.strip())
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or host not in YOUTUBE_HOSTS:
        return ""
    if host == "youtu.be":
        video = parts.path.strip("/")
    else:
        video = (urllib.parse.parse_qs(parts.query).get("v") or [""])[0]
    return f"https://www.youtube.com/watch?v={urllib.parse.quote(video, safe='')}" if video else ""

# How far apart, in seconds, a file's length and an iBroadcast track's may be
# for the loose title match to pair them.
LENGTH_SLACK = 2

# magpie_tags writes "<name>.retagging<ext>" next to a file while it rewrites
# the tags, then moves it over the original.
TAGGING_SUFFIXES = {".retagging"}

# Apple's own library packages (Music, TV, Photos) inside the library folders,
# and the folders the Music and TV apps keep them and their media in. Opening
# one makes macOS ask for Apple Music or Photos access, and none holds files
# Magpie saved, so the scan and the folder watcher stay out of them.
APPLE_LIBRARY_SUFFIXES = {".musiclibrary", ".tvlibrary", ".photoslibrary"}
APPLE_MEDIA_FOLDERS = {Path.home() / "Music" / "Music", Path.home() / "Movies" / "TV"}


def is_apple_library(path):
    path = Path(path)
    return path.suffix.lower() in APPLE_LIBRARY_SUFFIXES or path in APPLE_MEDIA_FOLDERS


def in_apple_library(path):
    path = Path(path)
    return any(is_apple_library(p) for p in (path, *path.parents))


# The index and beets' own files (its config folder and the backups it makes
# when it creates a database) share one folder of their own.
LIBRARY_DIR = magpie_paths.DIRS.data / "library"
DB_PATH = LIBRARY_DIR / "library.db"

# beets reads a user config from BEETSDIR; Magpie points it at its own folder
# so a beets setup elsewhere on this machine, or a BEETSDIR inherited from
# whatever started this process, never changes how Magpie behaves.
os.environ["BEETSDIR"] = str(LIBRARY_DIR)

try:
    from beets.library import Library, Item, ReadError  # noqa: E402
    AVAILABLE = True
    MISSING_REASON = ""
except ImportError as exc:  # pragma: no cover - depends on the environment
    Library = Item = ReadError = None
    AVAILABLE = False
    MISSING_REASON = f"the song index needs beets ({exc})"

# What a person sees when the song list can't start (the reason above goes to
# the log).
UNAVAILABLE = "Magpie's song list couldn't start. Saving from YouTube still works."

# A song's waveform: its loudest moment in each of WAVE_BARS equal stretches,
# read from the audio decoded to mono at WAVE_RATE samples a second, which is
# enough for the shape and reads a song in a fraction of a second.
WAVE_BARS = 72
WAVE_RATE = 2000


def file_md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_SUFFIXES


def fingerprint(path):
    """What recognizes a file after a move: its MD5 for audio, which pairing
    with iBroadcast also uses, and its byte count for video, which is never
    paired and can be too large to read through on every scan."""
    path = Path(path)
    return f"video:{path.stat().st_size}" if is_video(path) else file_md5(path)


def media_files(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = []
    for root, dirs, files in os.walk(folder):
        # Pruned before descending, so a skipped folder is never opened.
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and not is_apple_library(Path(root) / d)]
        for name in files:
            path = Path(root) / name
            if name.startswith(".") or path.suffix.lower() not in MEDIA_SUFFIXES:
                continue
            if len(path.suffixes) >= 2 and path.suffixes[-2] in TAGGING_SUFFIXES:
                continue
            if path.is_file():
                found.append(path)
    return sorted(found)


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def loose_title(text):
    """A title as the loose match compares it: without case or repeated spaces."""
    return " ".join(str(text or "").split()).casefold()


def peaks(samples, bars=WAVE_BARS):
    """The loudest sample in each of `bars` equal stretches of samples, as
    0–100 of the loudest of all. Silence is all zeros."""
    count = len(samples)
    if not count:
        return [0] * bars
    loudest = []
    for bar in range(bars):
        start = bar * count // bars
        chunk = samples[start:max((bar + 1) * count // bars, start + 1)]
        loudest.append(max(max(chunk), -min(chunk)) if chunk else 0)
    top = max(loudest)
    return [round(value * 100 / top) if top else 0 for value in loudest]


def read_waveform(path, ffmpeg, bars=WAVE_BARS):
    """Raises OSError when ffmpeg can't read it."""
    argv = [str(ffmpeg), "-v", "error", "-nostdin", "-i", str(path), "-vn",
            "-ac", "1", "-ar", str(WAVE_RATE), "-f", "s16le", "-"]
    extra = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=120, **extra)
    except subprocess.SubprocessError as exc:
        raise OSError(f"ffmpeg did not finish reading {path}: {exc}") from exc
    if proc.returncode != 0:
        raise OSError(proc.stderr.decode("utf-8", "replace")[-300:] or f"ffmpeg exit {proc.returncode}")
    samples = array.array("h")
    samples.frombytes(proc.stdout[:len(proc.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return peaks(samples, bars)


def decode_tracks(library):
    """{track id: {field: value}} for every iBroadcast track not in the trash.

    The library's tracks table is {id: [values], "map": {field: index}}; the
    map also holds nested sub-maps, and only integer indexes are row fields."""
    tracks = library.get("tracks", {})
    fields = {name: index for name, index in tracks.get("map", {}).items() if isinstance(index, int)}
    out = {}
    for key, values in tracks.items():
        if key == "map" or not str(key).isdigit():
            continue
        row = {name: (values[index] if index < len(values) else None) for name, index in fields.items()}
        if not row.get("trashed"):
            out[int(key)] = row
    return out


class SongIndex:
    """The beets database of songs, plus the pairing with iBroadcast.

    One lock serializes every change, so the startup scan, folder watching
    and request handlers never interleave writes."""

    def __init__(self, db_path=DB_PATH, log=lambda m: None):
        if not AVAILABLE:
            raise RuntimeError(MISSING_REASON)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.lib = Library(str(db_path), directory=str(Path(db_path).parent))
        self.log = log
        self.lock = threading.RLock()
        self.scanning = False
        self.on_change = None    # called after a scan or new files, outside the lock

    def _changed(self):
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception as exc:  # a listener must never break indexing
                self.log(f"library: change listener failed: {exc}")

    # ---- reading ----

    def _items(self):
        return list(self.lib.items())

    def get(self, song_id):
        """The beets entry for a song id, or None."""
        try:
            return self.lib.get_item(int(song_id))
        except (TypeError, ValueError):
            return None

    def song(self, item):
        path = item.filepath
        return {
            "id": item.id,
            "path": str(path),
            "name": path.stem,
            "title": item.title or path.stem,
            "album": item.album or "",
            "folder": item.get("magpie_folder", ""),
            "kind": "video" if is_video(path) else "audio",
            "artist": item.artist or "",
            "length": round(_float(item.length), 1),
            "size": _int(item.get("size")),
            "ib_track_id": _int(item.get("ib_track_id")),
            "pair_state": item.get("pair_state", "unpaired"),
            "missing": bool(_int(item.get("missing"))),
            "ib_state": item.get("ib_state", ""),
            "ib_message": item.get("ib_message", ""),
            "ib_action": item.get("ib_action", ""),
            "source_url": item.get("source_url") or "",
        }

    def songs(self):
        with self.lock:
            return sorted((self.song(i) for i in self._items()), key=lambda s: s["name"].casefold())

    def counts(self):
        songs = self.songs()
        audio = [s for s in songs if s["kind"] == "audio"]
        return {
            "songs": len(audio),
            "videos": len(songs) - len(audio),
            "paired": sum(1 for s in audio if s["pair_state"] == "paired"),
            "unpaired": sum(1 for s in audio if s["pair_state"] != "paired" and not s["missing"]),
            "missing": sum(1 for s in songs if s["missing"]),
        }

    def waveforms(self):
        """{song id: "12,40,…"} for every song whose waveform matches its file."""
        with self.lock:
            return {item.id: item.get("waveform") for item in self._items()
                    if item.get("waveform") and item.get("waveform_md5") == item.get("md5")}

    def needs_waveform(self):
        """(id, path, md5) of every song on disk whose waveform is missing or
        was read from an older version of the file. Videos have none."""
        with self.lock:
            return [(item.id, item.filepath, item.get("md5")) for item in self._items()
                    if not is_video(item.filepath) and not _int(item.get("missing"))
                    and item.get("waveform_md5") != item.get("md5")]

    def store_waveform(self, song_id, md5, bars):
        """Keep a waveform on its song, unless the file changed while it was read."""
        with self.lock:
            item = self.get(song_id)
            if item is None or item.get("md5") != md5:
                return False
            item["waveform"] = ",".join(str(int(b)) for b in bars)
            item["waveform_md5"] = md5
            item.store()
            return True

    # ---- indexing ----

    def _add(self, path, folder):
        """beets only reads its tags; a file whose
        tags cannot be read is still listed, by its file name."""
        try:
            item = Item.from_path(str(path))
        except ReadError as exc:
            self.log(f"library: cannot read tags of {path}: {exc}")
            item = Item(album_id=None, title=path.stem)
            item.path = str(path)
        item["magpie_folder"] = str(folder)
        item["md5"] = fingerprint(path)
        item["size"] = path.stat().st_size
        item["ib_track_id"] = 0
        item["pair_state"] = "unpaired"
        item["missing"] = 0
        item["source_url"] = youtube_link(item.get("comments"))
        self.lib.add(item)
        return item

    def scan(self, folders):
        """Make the index match what is on disk in the listed folders.

        A new file is added. A file that is gone is marked missing and keeps
        its pairing. A file that appears with the checksum of a missing one
        is the same song renamed or moved, so its entry gets the new path
        instead of a second entry being added. Songs of a folder taken off
        the list leave the index; their files are not touched."""
        with self.lock:
            self.scanning = True
            try:
                listed = {str(Path(f)) for f in folders}
                dropped = 0
                for item in self._items():
                    if item.get("magpie_folder") not in listed:
                        item.remove(delete=False)
                        dropped += 1
                items = self._items()
                by_path = {item.filepath: item for item in items}
                on_disk = {}
                for folder in folders:
                    for path in media_files(folder):
                        on_disk.setdefault(path, Path(folder))
                gone = [i for p, i in by_path.items() if p not in on_disk]
                added = moved = missing = 0
                gone_by_md5 = {}
                for item in gone:
                    gone_by_md5.setdefault(item.get("md5"), []).append(item)
                for path, folder in on_disk.items():
                    item = by_path.get(path)
                    if item is not None:
                        if _int(item.get("missing")):
                            item["missing"] = 0
                            item.store()
                        continue
                    digest = fingerprint(path)
                    twins = gone_by_md5.get(digest) or []
                    if twins:
                        twin = twins.pop(0)
                        twin.path = str(path)
                        twin["magpie_folder"] = str(folder)
                        twin["missing"] = 0
                        twin.store()
                        gone.remove(twin)
                        moved += 1
                        continue
                    self._add(path, folder)
                    added += 1
                for item in gone:
                    if not _int(item.get("missing")):
                        item["missing"] = 1
                        item.store()
                        missing += 1
                stats = {"added": added, "moved": moved, "missing": missing,
                         "dropped": dropped, "songs": len(self._items())}
            finally:
                self.scanning = False
        self.log(f"library scan: {stats}")
        self._changed()
        return stats

    def add_files(self, paths, folder, track_ids=None, links=None):
        """track_ids: {path: track id} the iBroadcast backup confirmed.
        links: {path: the YouTube link it was downloaded from}."""
        track_ids = track_ids or {}
        links = links or {}
        with self.lock:
            known = {item.filepath: item for item in self._items()}
            for path in map(Path, paths):
                if path.suffix.lower() not in MEDIA_SUFFIXES or not path.is_file():
                    continue
                item = known.get(path)
                if item is None:
                    item = self._add(path, folder)
                else:
                    item["md5"] = fingerprint(path)
                    item["size"] = path.stat().st_size
                    item["missing"] = 0
                tid = track_ids.get(str(path)) or track_ids.get(path)
                if tid:
                    item["ib_track_id"] = int(tid)
                    item["pair_state"] = "paired"
                link = youtube_link(links.get(str(path)) or links.get(path))
                if link:
                    item["source_url"] = link
                item.store()
        self._changed()

    def fill_links(self, links):
        """Give songs that have no YouTube link the one in links ({path: link})."""
        filled = 0
        with self.lock:
            for item in self._items():
                link = youtube_link(links.get(str(item.filepath)))
                if link and not item.get("source_url"):
                    item["source_url"] = link
                    item.store()
                    filled += 1
        return filled

    # ---- pairing ----

    def pair(self, library, md5s, exclude=()):
        """library is iBroadcast's library response, md5s its checksum set. A
        track already paired with a song is never given to a second one, and
        a track in exclude (deleted, waiting for Undo) never to any."""
        tracks = decode_tracks(library)
        with self.lock:
            items = [i for i in self._items() if not _int(i.get("missing")) and not is_video(i.filepath)]
            claimed = {_int(i.get("ib_track_id")) for i in items if i.get("pair_state") == "paired"}
            claimed |= {int(t) for t in exclude}
            claimed.discard(0)
            by_title, by_size = {}, {}
            for tid in sorted(tracks):
                by_title.setdefault((tracks[tid].get("title") or "").strip(), []).append(tid)
                by_size.setdefault(tracks[tid].get("size"), []).append(tid)

            def claim(candidates):
                for tid in candidates:
                    if tid not in claimed:
                        claimed.add(tid)
                        return tid
                return None

            pending = [i for i in items if i.get("pair_state") != "paired"]
            # Checksum hits first, so a retagged file cannot take a title an
            # identical file owns. The checksum list has no ids; iBroadcast's
            # size is the exact uploaded byte count, so title + size names
            # the track, and size alone is the fallback.
            rest = []
            for item in pending:
                names = self._names(item)
                size = _int(item.get("size"))
                if item.get("md5") in md5s:
                    tid = claim([t for n in names for t in by_title.get(n, []) if tracks[t].get("size") == size]) \
                        or claim(by_size.get(size, []))
                    if tid:
                        self._set_pair(item, tid)
                        continue
                rest.append(item)
            loose = []
            for item in rest:
                tid = claim([t for n in self._names(item) for t in by_title.get(n, [])])
                if tid:
                    self._set_pair(item, tid)
                else:
                    loose.append(item)
            self._pair_loosely(loose, tracks, claimed)
        counts = self.counts()
        self.log(f"library pairing: {counts}")
        return counts

    def _pair_loosely(self, items, tracks, claimed):
        """Pair what the exact passes left, by title without case or extra
        spaces, when the lengths agree. A pair is made only when the file has
        exactly one such track and the track exactly one such file, so a
        guess never joins the wrong two."""
        open_tracks = {tid: row for tid, row in tracks.items() if tid not in claimed}

        def close(item, row):
            mine, theirs = _float(item.length), _float(row.get("length"))
            return not mine or not theirs or abs(mine - theirs) <= LENGTH_SLACK

        def forms(item):
            return {loose_title(n) for n in self._names(item)} - {""}

        candidates = {}
        for item in items:
            mine = forms(item)
            candidates[item.id] = {tid for tid, row in open_tracks.items()
                                   if loose_title(row.get("title")) in mine and close(item, row)}
        suitors = {}
        for item_id, tids in candidates.items():
            for tid in tids:
                suitors.setdefault(tid, set()).add(item_id)
        for item in items:
            tids = candidates[item.id]
            if len(tids) == 1:
                tid = next(iter(tids))
                if suitors[tid] == {item.id}:
                    claimed.add(tid)
                    self._set_pair(item, tid)
                    self.log(f"library: paired {item.filepath.stem} with “{open_tracks[tid].get('title')}” by a loose title match")

    @staticmethod
    def _names(item):
        """iBroadcast titles a track from the title tag, else the file name."""
        stem = item.filepath.stem
        title = (item.title or "").strip()
        return [stem] + ([title] if title and title != stem else [])

    @staticmethod
    def _set_pair(item, tid):
        item["ib_track_id"] = int(tid)
        item["pair_state"] = "paired"
        if item.get("ib_state") in ("unverified", "failed", "uploading") and not _int(item.get("missing")):
            item["ib_state"], item["ib_message"], item["ib_action"] = "synced", "", ""
        item.store()

    def find(self, path):
        """The entry for a file path, or None."""
        with self.lock:
            for item in self._items():
                if item.filepath == Path(path):
                    return item
        return None

    def readd(self, path, folder, song_id):
        """List a file again under the id it had before it was deleted, when
        no other song has taken that id, so what the activity list says about
        it still points at it."""
        with self.lock:
            item = self._add(Path(path), folder)
            if song_id and item.id != song_id and self.get(song_id) is None:
                with self.lib.transaction() as tx:
                    tx.mutate("UPDATE items SET id = ? WHERE id = ?", (song_id, item.id))
                    tx.mutate("UPDATE item_attributes SET entity_id = ? WHERE entity_id = ?", (song_id, item.id))
                item = self.get(song_id)
            return item


class FolderWatcher:
    """Rescan the index shortly after anything changes in a library folder.

    Changes arrive in bursts (a save writes a temp file, then renames it), so
    one rescan runs a second after the last change instead of one per event."""

    DELAY = 1.0

    def __init__(self, index, folders_fn, log=lambda m: None):
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        self.index, self.folders_fn, self.log = index, folders_fn, log
        self.timer = None
        self.timer_lock = threading.Lock()
        watcher = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                if event.is_directory:
                    return
                paths = [event.src_path, getattr(event, "dest_path", "")]
                if all(not p or in_apple_library(p) for p in paths):
                    return     # Apple Music or TV updating its own library
                watcher.poke()

        self.handler = Handler()
        self.observer = Observer()
        self.observer.daemon = True
        self.watched = {}

    def refresh(self):
        wanted = {str(f) for f in self.folders_fn() if Path(f).is_dir()}
        for path in list(self.watched):
            if path not in wanted:
                self.observer.unschedule(self.watched.pop(path))
        for path in wanted - set(self.watched):
            self.watched[path] = self.observer.schedule(self.handler, path, recursive=True)

    def start(self):
        self.refresh()
        self.observer.start()

    def poke(self):
        with self.timer_lock:
            if self.timer:
                self.timer.cancel()
            self.timer = threading.Timer(self.DELAY, self._rescan)
            self.timer.daemon = True
            self.timer.start()

    def _rescan(self):
        try:
            self.index.scan(self.folders_fn())
        except Exception as exc:  # a failed rescan must not stop the watcher
            self.log(f"library rescan failed: {exc}")


class WaveformWorker:
    """Read every song's waveform in the background, one file at a time, and
    keep it on the song until the file changes.

    ffmpeg_fn returns the ffmpeg to read with, or None while it isn't
    installed yet. A file ffmpeg can't read is skipped until it changes."""

    RECHECK = 60.0

    def __init__(self, index, ffmpeg_fn, log=lambda m: None):
        self.index, self.ffmpeg_fn, self.log = index, ffmpeg_fn, log
        self.wake = threading.Event()
        self.unreadable = set()      # (song id, md5)

    def start(self):
        threading.Thread(target=self._run, name="magpie-waveforms", daemon=True).start()
        self.poke()

    def poke(self):
        self.wake.set()

    def pending(self):
        return sum(1 for song_id, _, md5 in self.index.needs_waveform() if (song_id, md5) not in self.unreadable)

    def run_once(self):
        ffmpeg = self.ffmpeg_fn()
        if not ffmpeg:
            return 0
        done = 0
        for song_id, path, md5 in self.index.needs_waveform():
            if (song_id, md5) in self.unreadable:
                continue
            try:
                bars = read_waveform(path, ffmpeg)
            except OSError as exc:
                self.unreadable.add((song_id, md5))
                self.log(f"library: no waveform for {Path(path).name}: {exc}")
                continue
            if self.index.store_waveform(song_id, md5, bars):
                done += 1
        if done:
            self.log(f"library: read {done} waveform(s)")
        return done

    def _run(self):
        while True:
            self.wake.wait(self.RECHECK)
            self.wake.clear()
            try:
                self.run_once()
            except Exception as exc:  # waveforms are decoration; never stop trying
                self.log(f"library: reading waveforms failed: {exc}")


# ---------------------------------------------------------------------------
# Editing: change and delete in both places, and the Sync view
# ---------------------------------------------------------------------------

class EditError(Exception):
    """An edit, delete or sync action refused before anything changed. The
    message is for the person using Magpie; action names the button that
    helps (retry, refresh, locate, edit_again, show_in_finder)."""

    def __init__(self, message, action="retry"):
        super().__init__(message)
        self.action = action


class LibraryEditor:
    """Change, delete and sync songs on this computer and in iBroadcast.

    A song's title, artist and album are the tags in its file; its file name
    is made from them by the name rule. The local half of every action
    happens first and is checked on disk. The iBroadcast half is confirmed
    from a fresh library download, never from the reply alone, and its
    outcome is kept on the song as ib_state ("synced", "unverified",
    "failed") with ib_message saying why.

    ib is the magpie_ibroadcast module and tags the magpie_tags module.
    ffmpeg() returns the ffmpeg to tag with; name_for(record) the file name
    the name rule gives a {title, artist, album} record; audio_dir() the
    folder songs downloaded from iBroadcast go to; backup_on() whether songs
    are backed up automatically; delete_remote() whether deleting a song also
    deletes its iBroadcast track, and delete_when() how (DELETE_WHEN);
    held_tracks() the iBroadcast tracks of deletes still waiting for Undo,
    which the Sync view leaves out."""

    def __init__(self, index, ib, tags, ffmpeg, name_for, log=lambda m: None, audio_dir=None,
                 backup_on=lambda: True, delete_remote=lambda: True, delete_when=lambda: "now",
                 held_tracks=lambda: set()):
        self.index, self.ib, self.tags, self.log = index, ib, tags, log
        self.ffmpeg, self.name_for = ffmpeg, name_for
        self.audio_dir = audio_dir
        self.backup_on = backup_on
        self.delete_remote = delete_remote
        self.delete_when = delete_when
        self.held_tracks = held_tracks
        self.lastmodified = ""
        self.last_counts = {}

    # ---- helpers ----

    def _token(self):
        token = self.ib.usable_token(self.log)
        if token is None:
            raise self.ib.not_connected()
        return token

    def _remote(self, token):
        """(tracks, albums, artists) from a fresh library download, trashed rows left out."""
        library = self.ib.fetch_library(token)
        return tuple({rid: row for rid, row in self.ib.decode_table(library.get(name)).items()
                      if not row.get("trashed")}
                     for name in ("tracks", "albums", "artists"))

    @staticmethod
    def _album_name(row, albums):
        return ((albums.get(_int(row.get("album_id"))) or {}).get("name") or "").strip()

    @staticmethod
    def _artist_name(row, artists):
        return ((artists.get(_int(row.get("artist_id"))) or {}).get("name") or "").strip()

    @staticmethod
    def _details(item):
        """The title, artist and album a song's file holds. A file with no
        title tag is titled by its name, as iBroadcast titles it."""
        return {"title": (item.title or "").strip() or item.filepath.stem,
                "artist": (item.artist or "").strip(),
                "album": (item.album or "").strip()}

    def _item(self, song_id):
        item = self.index.get(song_id)
        if item is None:
            raise EditError("That song is no longer in the list.", "refresh")
        return item

    def _write_tags(self, item, tags):
        """An empty value clears that tag."""
        path = item.filepath
        if not self.tags.set_tags(path, tags, self.ffmpeg()):
            raise EditError(f"Magpie couldn't update the details stored in “{path.stem}”. Nothing was changed.")
        for key, value in tags.items():
            setattr(item, key, value)
        item["md5"] = file_md5(path)
        item["size"] = path.stat().st_size

    def _mark(self, item, state, message="", remote=None, action=""):
        item["ib_state"] = state
        item["ib_message"] = message
        item["ib_action"] = action
        if remote is not None:   # the title and album both sides now agree on
            item["ib_title"], item["ib_album"] = remote
        item.store()

    # ---- pushing to iBroadcast ----

    def push(self, items, token=None):
        """Send each song's title, artist and album to its iBroadcast track
        with update_track, then confirm from a fresh download.

        A track moves to an artist or album by id, so one iBroadcast doesn't
        have yet is created first. An empty artist or album leaves
        iBroadcast's as it is."""
        try:
            self._push(items, token)
        except self.ib.IBroadcastError as exc:
            self.log(f"library: push failed: {exc} ({getattr(exc, 'detail', '')})")
            for item in items:
                self._mark(item, "failed", str(exc), action=exc.action)

    def _push(self, items, token=None):
        token = token or self._token()
        tracks, albums, artists = self._remote(token)
        album_ids, artist_ids = {}, {}
        for aid, row in sorted(albums.items()):
            album_ids.setdefault((row.get("name") or "").strip(), aid)
        for aid, row in sorted(artists.items()):
            artist_ids.setdefault((row.get("name") or "").strip(), aid)
        rows, wanted = [], {}
        for item in items:
            tid = _int(item.get("ib_track_id"))
            if not tid or tid not in tracks:
                self._mark(item, "failed", "This song isn't in iBroadcast anymore.", action="upload")
                continue
            mine = self._details(item)
            theirs = tracks[tid]
            row = {"file_id": tid}
            if (theirs.get("title") or "").strip() != mine["title"]:
                row["title"] = mine["title"]
            if mine["artist"] and self._artist_name(theirs, artists) != mine["artist"]:
                if mine["artist"] not in artist_ids:
                    artist_ids[mine["artist"]] = self.ib.create_artist(mine["artist"], token)
                    self.log(f"library: created the iBroadcast artist {mine['artist']!r}")
                row["artist_id"], row["artist"] = artist_ids[mine["artist"]], mine["artist"]
            if mine["album"] and self._album_name(theirs, albums) != mine["album"]:
                if mine["album"] not in album_ids:
                    owner = row.get("artist_id") or _int(theirs.get("artist_id"))
                    album_ids[mine["album"]] = self.ib.create_album(mine["album"], owner, token)
                    self.log(f"library: created the iBroadcast album {mine['album']!r}")
                row["album_id"], row["album"] = album_ids[mine["album"]], mine["album"]
            wanted[tid] = (item, mine)
            if len(row) > 1:
                rows.append(row)
        if rows:
            self.log(f"library: update_track {rows}")
            try:
                self.ib.update_tracks(rows, token)
            except self.ib.IBroadcastError as exc:
                self.log(f"library: update_track failed: {exc} ({getattr(exc, 'detail', '')})")
                for item, _ in wanted.values():
                    self._mark(item, "failed", str(exc), action=exc.action)
                return
        tracks, albums, artists = self._remote(token)
        for tid, (item, mine) in wanted.items():
            row = tracks.get(tid) or {}
            title, album, artist = ((row.get("title") or "").strip(), self._album_name(row, albums),
                                    self._artist_name(row, artists))
            if (title == mine["title"] and (not mine["album"] or album == mine["album"])
                    and (not mine["artist"] or artist == mine["artist"])):
                self._mark(item, "synced", "", (title, album))
            else:
                self._mark(item, "unverified",
                           f"iBroadcast still shows “{title}” by {artist or 'no artist'} "
                           f"in the album “{album or 'No album'}”.", action="send")

    # ---- title, artist and album ----

    def edit(self, song_id, title, artist, album, push=True):
        """Write a song's title, artist and album into its file, rename the
        file by the name rule, and send the change to its iBroadcast track.

        A video keeps its contents: only its name changes, from its title."""
        details = {"title": str(title or "").strip(), "artist": str(artist or "").strip(),
                   "album": str(album or "").strip()}
        with self.index.lock:
            item = self._item(song_id)
            path = item.filepath
            if _int(item.get("missing")) or not path.is_file():
                raise EditError(f"“{path.stem}” isn't in its folder anymore.", "locate")
            if not details["title"]:
                raise EditError("A song needs a title.", "edit_again")
            video = is_video(path)
            previous = self._details(item)
            stem = self.name_for({"title": details["title"]} if video else details)
            dest = path.with_name(stem + path.suffix)
            if dest != path and dest.exists() and not os.path.samefile(dest, path):
                raise EditError(f"There's already a song called “{stem}” in {path.parent.name}. "
                                "Choose another title.", "edit_again")
            if dest != path:
                os.rename(path, dest)
                item.path = str(dest)
            try:
                if video:
                    item.title = details["title"]
                else:
                    self._write_tags(item, details)
            except EditError:
                if dest != path:
                    os.rename(dest, path)
                    item.path = str(path)
                raise
            item.store()
            self.log(f"library: edited {path.stem}: {previous} -> {details}, named {stem}")
            if push and item.get("pair_state") == "paired":
                self._mark(item, "sending")
                self.push([item])
            elif push:
                self.back_up_edited(item)
            return {"song": self.index.song(item), "previous": previous}

    # ---- folder ----

    def move(self, song_id, folder, library_folder):
        """Move a song's file into another folder, keeping its name, its
        details and its iBroadcast track, which a move doesn't change.
        library_folder is the listed folder that holds the new one."""
        folder = Path(folder)
        with self.index.lock:
            item = self._item(song_id)
            path = item.filepath
            if _int(item.get("missing")) or not path.is_file():
                raise EditError(f"“{path.stem}” isn't in its folder anymore.", "locate")
            if not folder.is_dir():
                raise EditError("That folder isn't available. Choose another.", "choose_folder")
            previous = str(path.parent)
            dest = folder / path.name
            if dest != path:
                if dest.exists():
                    raise EditError(f"There's already a song called “{path.stem}” in {folder.name}. "
                                    "Change one of their titles first.", "none")
                shutil.move(str(path), str(dest))
                item.path = str(dest)
            item["magpie_folder"] = str(library_folder)
            item.store()
            self.log(f"library: moved {path} -> {dest}")
            return {"song": self.index.song(item), "previous_folder": previous}

    def back_up_edited(self, item):
        if is_video(item.filepath) or _int(item.get("missing")) or not self.backup_on():
            return
        self._mark(item, "uploading")
        threading.Thread(target=self._upload_ids, args=([item.id],), name="magpie-upload", daemon=True).start()

    # ---- delete, Undo, and the end of the wait ----

    def _when(self):
        when = self.delete_when()
        return when if when in DELETE_WHEN else "now"

    @staticmethod
    def _hold(item):
        """Move a song's file into the hidden folder of its library folder."""
        path = item.filepath
        home = Path(item.get("magpie_folder") or path.parent)
        if not home.is_dir() or home not in path.parents:
            home = path.parent
        place = home / HOLD_FOLDER / secrets.token_hex(6)
        place.mkdir(parents=True, exist_ok=True)
        dest = place / path.name
        shutil.move(str(path), str(dest))
        return dest

    def delete(self, song_ids, on_held=lambda record: None):
        """Move songs' files into the hidden folder, take them off the list,
        and deal with their iBroadcast tracks as delete_when() says, when
        delete_remote() is on. A song whose iBroadcast half fails stays
        listed as failed. Without the iBroadcast half, its track stays and
        shows as only in iBroadcast.

        Each outcome carries a record of what Undo needs; on_held(record) is
        called as soon as a file is in the hidden folder, before iBroadcast is
        asked anything."""
        when = self._when() if self.delete_remote() else "kept"
        with self.index.lock:
            items, stuck, records = [], {}, {}
            for song_id in song_ids:
                item = self.index.get(song_id)
                if item is None:
                    continue
                tid = _int(item.get("ib_track_id"))
                record = {"song_id": item.id, "name": item.filepath.stem, "path": str(item.filepath), "held": "",
                          "folder": item.get("magpie_folder", ""), "ib_track_id": tid,
                          "ib": when if tid else "kept", "source_url": item.get("source_url") or "",
                          "ib_title": item.get("ib_title"), "ib_album": item.get("ib_album")}
                if item.filepath.is_file():
                    try:
                        record["held"] = str(self._hold(item))
                    except OSError as exc:
                        self.log(f"library: could not set {item.filepath} aside: {exc}")
                        stuck[item.id] = {"deleted": False, "action": "show_in_finder",
                                          "error": f"“{item.filepath.stem}” couldn't be deleted because "
                                                   "another app is using it. Quit that app, then try again."}
                        continue
                    self.log(f"library: set {item.filepath} aside in {record['held']}")
                records[item.id] = record
                on_held(record)
                item["missing"] = 1
                item["ib_state"], item["ib_message"] = "deleting", ""
                item.store()
                items.append(item)
            paired = [i for i in items if records[i.id]["ib"] in ("now", "trash")]
            paired_ids = {i.id for i in paired}
            results = {}
            if paired:
                try:
                    token = self._token()
                    ids = [_int(i.get("ib_track_id")) for i in paired]
                    if when == "trash":
                        self.ib.trash_tracks(ids, token)
                    else:
                        self.ib.delete_tracks(ids, token)
                        self.ib.forget_sent([i.get("md5") for i in paired])
                    tracks, _, _ = self._remote(token)
                    for item in paired:
                        if _int(item.get("ib_track_id")) in tracks:
                            self._mark(item, "failed", "iBroadcast didn't delete this song.", action="retry")
                except self.ib.IBroadcastError as exc:
                    self.log(f"library: delete failed: {exc} ({getattr(exc, 'detail', '')})")
                    for item in paired:
                        self._mark(item, "failed", str(exc), action=exc.action)
            results.update(stuck)
            for item in items:
                if item.get("ib_state") == "failed" and item.id in paired_ids:
                    results[item.id] = {"deleted": False, "error": item.get("ib_message"),
                                        "action": item.get("ib_action") or "retry", "record": records[item.id]}
                else:
                    results[item.id] = {"deleted": True, "record": records[item.id]}
                    item.remove(delete=False)
            self.log(f"library: delete {results}")
            return results

    def delete_remote_tracks(self, track_ids):
        """Delete tracks that only iBroadcast has, as delete_when() says."""
        when = self._when()
        ids = [int(t) for t in track_ids]
        token = self._token()
        before, _, _ = self._remote(token)
        if when == "trash":
            self.ib.trash_tracks(ids, token)
        elif when == "now":
            self.ib.delete_tracks(ids, token)
        after, _, _ = self._remote(token)
        out = {}
        for tid in ids:
            record = {"ib_track_id": tid, "ib": when, "held": "", "path": "",
                      "name": ((before.get(tid) or {}).get("title") or "").strip()}
            out[tid] = {"deleted": when == "later" or tid not in after, "record": record}
        return out

    @staticmethod
    def undoable(record):
        return bool(record.get("held")) or (record.get("ib") in ("trash", "later") and record.get("ib_track_id"))

    def restore(self, records):
        """Undo deletes: each file goes back where it was and onto the list,
        paired with its iBroadcast track again. A track in iBroadcast's trash
        is restored; one deleted for good is uploaded again, as a new track.
        Returns {record index: outcome}."""
        outcomes, restore_ids, uploads, back = {}, [], [], {}
        with self.index.lock:
            for n, record in enumerate(records):
                if record.get("restored"):
                    outcomes[n] = {"ok": True}
                    continue
                if not self.undoable(record):
                    outcomes[n] = {"ok": False, "action": "none",
                                   "error": "iBroadcast deleted this song for good, so it can't be put back."}
                    continue
                tid, mode = _int(record.get("ib_track_id")), record.get("ib")
                item = None
                if record.get("held"):
                    held, original = Path(record["held"]), Path(record["path"])
                    existing = self.index.find(original)
                    if existing is not None and tid and _int(existing.get("ib_track_id")) == tid and mode == "now":
                        mode = "trash"     # the delete didn't finish, so the track may only be in the trash
                    if not held.is_file():
                        outcomes[n] = {"ok": False, "action": "none",
                                       "error": f"“{record['name']}” isn't in Recently Deleted anymore."}
                        continue
                    if original.exists():
                        outcomes[n] = {"ok": False, "action": "none",
                                       "error": f"There's already a song called “{original.stem}” in "
                                                f"{original.parent.name}. Rename it first."}
                        continue
                    original.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(held), str(original))
                    record["held"] = ""
                    try:
                        held.parent.rmdir()
                    except OSError:
                        pass
                    item = self.index.find(original) or self.index.readd(
                        original, record.get("folder") or original.parent, record.get("song_id"))
                    item["missing"] = 0
                    item["magpie_folder"] = record.get("folder") or str(original.parent)
                    if record.get("source_url"):
                        item["source_url"] = record["source_url"]
                    item["ib_state"], item["ib_message"], item["ib_action"] = "", "", ""
                    item["ib_track_id"], item["pair_state"] = 0, "unpaired"
                    if tid and mode in ("kept", "later"):
                        item["ib_track_id"], item["pair_state"] = tid, "paired"
                        if record.get("ib_title") is not None:
                            item["ib_title"], item["ib_album"] = record["ib_title"], record.get("ib_album")
                    item.store()
                    self.log(f"library: put {original} back")
                    if tid and mode == "now" and not is_video(original):
                        uploads.append(item.id)
                if tid and mode == "trash":
                    restore_ids.append(tid)
                    back[tid] = (n, item, record)
                else:
                    outcomes[n] = {"ok": True}
            if restore_ids:
                try:
                    token = self._token()
                    self.ib.restore_tracks(restore_ids, token)
                    tracks, _, _ = self._remote(token)
                except self.ib.IBroadcastError as exc:
                    self.log(f"library: restore failed: {exc} ({getattr(exc, 'detail', '')})")
                    tracks = None
                for tid, (n, item, record) in back.items():
                    if item is None and record.get("path"):
                        item = self.index.find(record["path"])
                    if tracks is not None and tid in tracks:
                        outcomes[n] = {"ok": True}
                        if item is not None:
                            item["ib_track_id"], item["pair_state"] = tid, "paired"
                            if record.get("ib_title") is not None:
                                item["ib_title"], item["ib_album"] = record["ib_title"], record.get("ib_album")
                            self._mark(item, "synced")
                    else:
                        outcomes[n] = {"ok": False, "action": "retry",
                                       "error": "iBroadcast didn't put this song back. Try again in a minute."}
                        if item is not None:
                            self._mark(item, "failed", "iBroadcast didn't put this song back.", action="upload")
        for song_id in uploads:
            item = self.index.get(song_id)
            if item is not None:
                self._mark(item, "uploading")
        if uploads:
            threading.Thread(target=self._upload_ids, args=(uploads,), name="magpie-upload", daemon=True).start()
        self.index._changed()
        return outcomes

    def purge(self, records):
        """The end of the wait: held files go to the Trash, and tracks kept for
        Undo are deleted for good. A track a song on the list is paired with
        again is left alone. Raises IBroadcastError to be tried again later."""
        from send2trash import send2trash

        with self.index.lock:
            claimed = {_int(i.get("ib_track_id")) for i in self.index._items()}
        trashed = [r["ib_track_id"] for r in records if r.get("ib") == "trash" and r.get("ib_track_id")]
        waiting = [r["ib_track_id"] for r in records if r.get("ib") == "later" and r.get("ib_track_id")
                   and r["ib_track_id"] not in claimed]
        if trashed or waiting:
            token = self._token()
            self.ib.empty_trash(trashed, token)
            self.ib.delete_tracks(waiting, token)
        for record in records:
            held = Path(record["held"]) if record.get("held") else None
            if held is not None and held.exists():
                send2trash(str(held))
                try:
                    held.parent.rmdir()
                except OSError:
                    pass
        self.log(f"library: finished {len(records)} delete(s) after {HOLD_DAYS} days")

    # ---- the Sync view ----

    def sync_view(self):
        """Every difference between the folders and iBroadcast, by track id.

        Groups and the action each offers:
          renamed_in_ibroadcast iBroadcast's title or album changed: use_ibroadcast
          changed_on_mac        the file's title or album changed: send
          not_in_ibroadcast     no track paired: upload
          only_in_ibroadcast    a track no file is paired with: delete_remote
          missing               the file is gone: delete"""
        token = self._token()
        tracks, albums, artists = self._remote(token)
        md5s = self.ib.library_md5s(token)
        groups = {key: [] for key in ("renamed_in_ibroadcast", "changed_on_mac", "not_in_ibroadcast",
                                      "only_in_ibroadcast", "missing")}
        claimed, matching = set(), 0
        with self.index.lock:
            for item in self.index._items():
                if is_video(item.filepath):
                    continue
                song = self.index.song(item)
                tid = song["ib_track_id"]
                if tid:
                    claimed.add(tid)
                if song["missing"]:
                    groups["missing"].append(song)
                    continue
                row = tracks.get(tid)
                if song["pair_state"] != "paired" or row is None:
                    groups["not_in_ibroadcast"].append(song)
                    continue
                mine = self._details(item)
                remote = ((row.get("title") or "").strip(), self._album_name(row, albums))
                entry = {**song, "local": {"title": mine["title"], "album": mine["album"]},
                         "remote": {"title": remote[0], "album": remote[1]}}
                if remote[0] != mine["title"] or (mine["album"] and remote[1] != mine["album"]):
                    baseline = (item.get("ib_title"), item.get("ib_album"))
                    if baseline[0] is not None:
                        in_ibroadcast = remote != tuple(baseline)
                    else:            # no record yet: unchanged bytes mean the edit was made there
                        in_ibroadcast = item.get("md5") in md5s
                    groups["renamed_in_ibroadcast" if in_ibroadcast else "changed_on_mac"].append(entry)
                else:
                    matching += 1
                    if item.get("ib_title") is None:
                        item["ib_title"], item["ib_album"] = remote
                        item.store()
        held = {int(t) for t in self.held_tracks()}
        groups["only_in_ibroadcast"] = sorted(
            ({"ib_track_id": tid, "remote": {"title": (row.get("title") or "").strip(),
                                             "album": self._album_name(row, albums),
                                             "artist": self._artist_name(row, artists),
                                             "length": _float(row.get("length"))}}
             for tid, row in tracks.items() if tid not in claimed and tid not in held),
            key=lambda e: e["remote"]["title"].casefold())
        counts = {"matching": matching, **{key: len(value) for key, value in groups.items()}}
        counts["to_review"] = sum(len(value) for value in groups.values())
        self.last_counts = counts
        return {"counts": counts, "groups": groups}

    def apply(self, action, ids):
        """Resolve Sync view entries. ids are song ids, or track ids for
        delete_remote and download. Returns {id: outcome}."""
        if action == "delete_remote":
            return self.delete_remote_tracks(ids)
        if action == "delete":
            return self.delete(ids)
        if action == "download":
            return self.download(ids)
        outcomes = {}
        with self.index.lock:
            items = [self._item(i) for i in ids]
            if action == "use_ibroadcast":
                token = self._token()
                tracks, albums, _ = self._remote(token)
                for item in items:
                    row = tracks.get(_int(item.get("ib_track_id"))) or {}
                    title = (row.get("title") or "").strip()
                    if not title:
                        outcomes[item.id] = {"ok": False,
                                             "error": "iBroadcast has no title for this song, so nothing was changed."}
                        continue
                    mine = self._details(item)
                    album = self._album_name(row, albums) or mine["album"]
                    try:
                        self.edit(item.id, title, mine["artist"], album, push=False)
                    except EditError as exc:
                        outcomes[item.id] = {"ok": False, "error": str(exc), "action": exc.action}
                        continue
                    self._mark(self.index.get(item.id), "synced", "", (title, self._album_name(row, albums)))
                    outcomes[item.id] = {"ok": True}
            elif action == "send":
                for item in items:
                    self._mark(item, "sending")
                self.push(items)
                for i in items:
                    now = self.index.get(i.id)
                    outcomes[i.id] = {"ok": now.get("ib_state") == "synced",
                                      "error": now.get("ib_message", ""), "action": now.get("ib_action", "")}
            elif action == "upload":
                # Uploading waits for iBroadcast to show each song, which can take
                # minutes, so it runs in the background; each song's state says
                # where it stands, and the list stays usable meanwhile.
                items = [item for item in items if not is_video(item.filepath)]
                for item in items:
                    self._mark(item, "uploading")
                ids = [item.id for item in items]
                threading.Thread(target=self._upload_ids, args=(ids,), name="magpie-upload", daemon=True).start()
                outcomes = {i: {"started": True} for i in ids}
            else:
                raise EditError("Magpie didn't recognise that action.", "refresh")
        return outcomes

    def upload_now(self, ids):
        """Back songs up and wait until iBroadcast shows them or says why not."""
        with self.index.lock:
            items = [self._item(i) for i in ids]
            items = [item for item in items if not is_video(item.filepath)]
            for item in items:
                self._mark(item, "uploading")
        self._upload_ids([item.id for item in items])
        outcomes = {}
        for item in items:
            now = self.index.get(item.id)
            if now is None:
                continue
            ok = now.get("ib_state") == "synced"
            outcomes[item.id] = {"ok": ok} if ok else {"ok": False, "error": now.get("ib_message", ""),
                                                       "action": now.get("ib_action") or "retry"}
        return outcomes

    def _upload_ids(self, ids):
        """Runs without the index lock while it waits for iBroadcast."""
        items = [self.index.get(i) for i in ids]
        items = [i for i in items if i is not None]
        paths = [item.filepath for item in items if item.filepath.is_file()]
        found = {}
        status, detail, action = self.ib.backup(paths, self.log, track_ids=found)
        if status in ("skipped", "confirmed") and len(found) < len(paths):
            try:      # already there, by checksum: pair it rather than call it refused
                token = self._token()
                self.index.pair(self.ib.fetch_library(token), self.ib.library_md5s(token))
            except self.ib.IBroadcastError as exc:
                self.log(f"library: pairing after backup failed: {exc}")
        with self.index.lock:
            for item in items:
                item = self.index.get(item.id)
                if item is None:
                    continue
                tid = found.get(str(item.filepath))
                if tid:
                    item["ib_track_id"], item["pair_state"] = int(tid), "paired"
                    self._mark(item, "synced")
                elif item.get("pair_state") == "paired":
                    self._mark(item, "synced")
                elif status == "unconfirmed":
                    self._mark(item, "unverified", detail, action="")
                else:
                    self._mark(item, "failed", detail or "iBroadcast didn't accept this song.", action=action or "retry")

    def retry_waiting(self, actions=("connect_ibroadcast", "retry")):
        """Carry out work that failed because iBroadcast wasn't connected or
        reachable: back up, send changed details, or finish deleting."""
        with self.index.lock:
            waiting = [i for i in self.index._items()
                       if i.get("ib_state") in ("failed", "unverified") and i.get("ib_action") in actions]
        uploads = [i for i in waiting if not _int(i.get("missing")) and i.get("pair_state") != "paired"]
        renames = [i for i in waiting if not _int(i.get("missing")) and i.get("pair_state") == "paired"]
        deletes = [i.id for i in waiting if _int(i.get("missing")) and _int(i.get("ib_track_id"))]
        if uploads:
            for item in uploads:
                self._mark(item, "uploading")
            self._upload_ids([i.id for i in uploads])
        if renames:
            self.push(renames)
        if deletes:
            self.delete(deletes)
        return len(uploads) + len(renames) + len(deletes)

    def back_up(self, path):
        item = self.index.find(path)
        if item is None:
            raise EditError("Magpie can't find that song anymore.", "none")
        if is_video(item.filepath):
            raise EditError("Videos stay on this Mac; iBroadcast holds music only.", "none")
        self._mark(item, "uploading")
        threading.Thread(target=self._upload_ids, args=([item.id],), name="magpie-upload", daemon=True).start()

    # ---- bringing a song from iBroadcast to this Mac ----

    def download(self, track_ids):
        """Save iBroadcast tracks into the audio folder, named by the name rule
        and tagged with their title, artist, album and track number.
        iBroadcast streams at the account's bitrate, not the file as uploaded.
        Returns {track id: {"ok": ...}}."""
        folder = self.audio_folder()
        token = self._token()
        tracks, albums, artists = self._remote(token)
        with self.index.lock:
            claimed = {_int(i.get("ib_track_id")) for i in self.index._items()}
        outcomes = {}
        for tid in (int(t) for t in track_ids):
            row = tracks.get(tid)
            if row is None:
                outcomes[tid] = {"ok": False, "error": "This song isn't in iBroadcast anymore.", "action": "refresh"}
                continue
            if tid in claimed:
                outcomes[tid] = {"ok": False, "error": "This song is already on this Mac.", "action": "refresh"}
                continue
            details = {"title": (row.get("title") or "").strip() or f"iBroadcast {tid}",
                       "artist": self._artist_name(row, artists), "album": self._album_name(row, albums)}
            stem = self.name_for(details)
            dest = Path(folder) / f"{stem}.mp3"
            if dest.exists():
                outcomes[tid] = {"ok": False, "action": "none",
                                 "error": f"There's already a file called “{stem}” in {Path(folder).name}."}
                continue
            try:
                self.ib.download_track(tid, row.get("file") or "", dest, token)
            except self.ib.IBroadcastError as exc:
                self.log(f"library: download {tid} failed: {exc} ({getattr(exc, 'detail', '')})")
                outcomes[tid] = {"ok": False, "error": str(exc), "action": exc.action}
                continue
            with self.index.lock:
                item = self.index.find(dest) or self.index._add(dest, folder)
                tags = dict(details, **({"track": _int(row.get("track"))} if _int(row.get("track")) else {}))
                try:
                    self._write_tags(item, tags)
                except EditError as exc:
                    self.log(f"library: downloaded {stem} but could not tag it: {exc}")
                item["ib_track_id"], item["pair_state"] = tid, "paired"
                self._mark(item, "synced", "", (details["title"], details["album"]))
            self.log(f"library: downloaded iBroadcast track {tid} to {dest}")
            outcomes[tid] = {"ok": True}
        return outcomes

    def audio_folder(self):
        if self.audio_dir is None:
            raise EditError("Magpie doesn't know which folder to save into. Choose one in Settings.", "choose_folder")
        return self.audio_dir()

    # ---- noticing changes made in iBroadcast ----

    def check_remote(self):
        """Recount the Sync view when iBroadcast's library changed since the
        last check. Costs one status request when nothing changed."""
        token = self._token()
        stamp = self.ib.library_lastmodified(token)
        if stamp and stamp == self.lastmodified:
            return False
        self.sync_view()
        self.lastmodified = stamp
        return True
