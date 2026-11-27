#!/usr/bin/env python3
"""The song index behind the library app.

Every audio file in the library folders is one song in a beets library
database, added where it is: no autotagging, copying, moving or tag writes.
Each song carries Magpie's own fields next to what beets reads from the file:

    magpie_folder  the library folder the file is in
    md5, size      the file's checksum and byte count, for pairing
    ib_track_id    the iBroadcast track the file is paired with, 0 if none
    pair_state     "paired" or "unpaired"
    missing        1 when the file is no longer on disk, else 0

Pairing joins each file to its iBroadcast track once, by checksum first, then
title and exact size, then title alone, each track paired to one file at
most. After that the track id is the identity, so a renamed or retagged file
stays paired.

beets, watchdog and send2trash are optional: without them the server runs
without the song index and reports the library as unavailable.
"""

import hashlib
import os
import threading
from pathlib import Path

import magpie_paths

AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma", ".aiff"}

# magpie_tags writes "<name>.tagging<ext>" or "<name>.retagging<ext>" next to
# a file while it rewrites the tags, then moves it over the original.
TAGGING_SUFFIXES = {".tagging", ".retagging"}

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


def file_md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def audio_files(folder):
    """Audio files under folder, playlist subfolders included, skipping hidden
    files and folders."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = []
    for path in folder.rglob("*"):
        if path.suffix.lower() not in AUDIO_SUFFIXES or not path.is_file():
            continue
        if len(path.suffixes) >= 2 and path.suffixes[-2] in TAGGING_SUFFIXES:
            continue
        if any(part.startswith(".") for part in path.relative_to(folder).parts):
            continue
        found.append(path)
    return sorted(found)


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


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
            "size": _int(item.get("size")),
            "ib_track_id": _int(item.get("ib_track_id")),
            "pair_state": item.get("pair_state", "unpaired"),
            "missing": bool(_int(item.get("missing"))),
            "ib_state": item.get("ib_state", ""),
            "ib_message": item.get("ib_message", ""),
            "ib_action": item.get("ib_action", ""),
        }

    def songs(self):
        with self.lock:
            return sorted((self.song(i) for i in self._items()), key=lambda s: s["name"].casefold())

    def counts(self):
        songs = self.songs()
        return {
            "songs": len(songs),
            "paired": sum(1 for s in songs if s["pair_state"] == "paired"),
            "unpaired": sum(1 for s in songs if s["pair_state"] != "paired" and not s["missing"]),
            "missing": sum(1 for s in songs if s["missing"]),
        }

    # ---- indexing ----

    def _add(self, path, folder):
        """Index one file where it is. beets only reads its tags; a file whose
        tags cannot be read is still listed, by its file name."""
        try:
            item = Item.from_path(str(path))
        except ReadError as exc:
            self.log(f"library: cannot read tags of {path}: {exc}")
            item = Item(album_id=None, title=path.stem)
            item.path = str(path)
        item["magpie_folder"] = str(folder)
        item["md5"] = file_md5(path)
        item["size"] = path.stat().st_size
        item["ib_track_id"] = 0
        item["pair_state"] = "unpaired"
        item["missing"] = 0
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
                    for path in audio_files(folder):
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
                    digest = file_md5(path)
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
        return stats

    def add_files(self, paths, folder, track_ids=None):
        """Index files a stash just saved, and store any track ids the
        iBroadcast backup confirmed ({path: track id})."""
        track_ids = track_ids or {}
        with self.lock:
            known = {item.filepath: item for item in self._items()}
            for path in map(Path, paths):
                if path.suffix.lower() not in AUDIO_SUFFIXES or not path.is_file():
                    continue
                item = known.get(path)
                if item is None:
                    item = self._add(path, folder)
                else:
                    item["md5"] = file_md5(path)
                    item["size"] = path.stat().st_size
                    item["missing"] = 0
                tid = track_ids.get(str(path)) or track_ids.get(path)
                if tid:
                    item["ib_track_id"] = int(tid)
                    item["pair_state"] = "paired"
                item.store()

    # ---- pairing ----

    def pair(self, library, md5s):
        """Pair every unpaired song with an iBroadcast track.

        library is iBroadcast's library response, md5s its checksum set. A
        track already paired with a song is never given to a second one."""
        tracks = decode_tracks(library)
        with self.lock:
            items = [i for i in self._items() if not _int(i.get("missing"))]
            claimed = {_int(i.get("ib_track_id")) for i in items if i.get("pair_state") == "paired"}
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
            for item in rest:
                tid = claim([t for n in self._names(item) for t in by_title.get(n, [])])
                if tid:
                    self._set_pair(item, tid)
        counts = self.counts()
        self.log(f"library pairing: {counts}")
        return counts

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
                if not event.is_directory:
                    watcher.poke()

        self.handler = Handler()
        self.observer = Observer()
        self.observer.daemon = True
        self.watched = {}

    def refresh(self):
        """Watch exactly the folders on the list that exist."""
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


# ---------------------------------------------------------------------------
# Editing: rename and delete in both places, and the Sync view
# ---------------------------------------------------------------------------

class EditError(Exception):
    """A rename, delete or sync action refused before anything changed. The
    message is for the person using Magpie; action names the button that
    helps (retry, refresh, locate, rename_again, show_in_finder)."""

    def __init__(self, message, action="retry"):
        super().__init__(message)
        self.action = action


class LibraryEditor:
    """Rename, delete and sync songs on this computer and in iBroadcast.

    The local half of every action happens first and is checked on disk. The
    iBroadcast half is confirmed from a fresh library download, never from
    the reply alone, and its outcome is kept on the song as ib_state
    ("synced", "unverified", "failed") with ib_message saying why.

    ib is the magpie_ibroadcast module; tags the magpie_tags module; settings()
    returns (sanitize, aliases, ffmpeg path)."""

    def __init__(self, index, ib, tags, settings, log=lambda m: None):
        self.index, self.ib, self.tags, self.settings, self.log = index, ib, tags, settings, log
        self.lastmodified = ""
        self.last_counts = {}

    # ---- helpers ----

    def _token(self):
        token = self.ib.usable_token(self.log)
        if token is None:
            raise self.ib.not_connected()
        return token

    def _remote(self, token):
        """(tracks, albums) from a fresh library download, trashed rows left out."""
        library = self.ib.fetch_library(token)
        tracks = {tid: row for tid, row in self.ib.decode_table(library.get("tracks")).items()
                  if not row.get("trashed")}
        albums = {aid: row for aid, row in self.ib.decode_table(library.get("albums")).items()
                  if not row.get("trashed")}
        return tracks, albums

    @staticmethod
    def _album_name(row, albums):
        return ((albums.get(_int(row.get("album_id"))) or {}).get("name") or "").strip()

    def _expected(self, stem):
        """The title and album a file name means: the whole name, and the
        part before the first underscore through the alias table."""
        _, aliases, _ = self.settings()
        album, title = self.tags.parse_name(stem, aliases)
        return title, album or ""

    def _item(self, song_id):
        item = self.index.get(song_id)
        if item is None:
            raise EditError("That song is no longer in the list.", "refresh")
        return item

    def _retag(self, item, title, album):
        """Write the title, and the album when the name has one, into the
        file, and refresh the entry. A name with no album part leaves the
        file's own album tag as it is."""
        _, _, ffmpeg = self.settings()
        path = item.filepath
        tags = {"title": title, **({"album": album} if album else {})}
        if not self.tags.set_tags(path, tags, ffmpeg):
            raise EditError(f"Magpie couldn't update the details stored in “{path.stem}”. Nothing was changed.")
        item.title = title
        if album:
            item.album = album
        item["md5"] = file_md5(path)
        item["size"] = path.stat().st_size

    def _mark(self, item, state, message="", remote=None, action=""):
        item["ib_state"] = state
        item["ib_message"] = message
        item["ib_action"] = action
        if remote is not None:   # the values both sides now agree on
            item["ib_title"], item["ib_album"] = remote
        item.store()

    # ---- pushing to iBroadcast ----

    def push(self, items, token=None, track_numbers=False):
        """Send each song's file-name title and album to its iBroadcast track
        with update_track, then confirm from a fresh download.

        A song whose album exists in iBroadcast is moved into it by album_id.
        A song whose album does not exist yet is sent the album name alone;
        the confirmation shows whether iBroadcast accepted that."""
        try:
            self._push(items, token, track_numbers)
        except self.ib.IBroadcastError as exc:
            self.log(f"library: push failed: {exc} ({getattr(exc, 'detail', '')})")
            for item in items:
                self._mark(item, "failed", str(exc), action=exc.action)

    def _push(self, items, token=None, track_numbers=False):
        token = token or self._token()
        tracks, albums = self._remote(token)
        album_ids = {}
        for aid, row in sorted(albums.items()):
            album_ids.setdefault((row.get("name") or "").strip(), aid)
        rows, wanted = [], {}
        for item in items:
            tid = _int(item.get("ib_track_id"))
            if not tid or tid not in tracks:
                self._mark(item, "failed", "This song isn't in iBroadcast anymore.", action="upload")
                continue
            title, album = self._expected(item.filepath.stem)
            row = {"file_id": tid}
            if (tracks[tid].get("title") or "").strip() != title:
                row["title"] = title
            if album and self._album_name(tracks[tid], albums) != album:
                if album in album_ids:
                    row["album_id"] = album_ids[album]
                row["album"] = album
            if track_numbers and _int(item.track) != _int(tracks[tid].get("track")):
                row["track_no"] = _int(item.track)
            wanted[tid] = (item, title, album)
            if len(row) > 1:
                rows.append(row)
        if rows:
            self.log(f"library: update_track {rows}")
            try:
                self.ib.update_tracks(rows, token)
            except self.ib.IBroadcastError as exc:
                self.log(f"library: update_track failed: {exc} ({getattr(exc, 'detail', '')})")
                for item, _, _ in wanted.values():
                    self._mark(item, "failed", str(exc), action=exc.action)
                return
        tracks, albums = self._remote(token)
        for tid, (item, title, album) in wanted.items():
            row = tracks.get(tid) or {}
            got = ((row.get("title") or "").strip(), self._album_name(row, albums))
            if got[0] == title and (not album or got[1] == album):
                self._mark(item, "synced", "", got)
            elif album and got[1] != album and got[0] == title:
                self._mark(item, "unverified",
                           f"Renamed in iBroadcast, but it stays in the album “{got[1] or 'No album'}”: "
                           f"iBroadcast only moves songs into albums it already has. Once iBroadcast has "
                           f"another song in “{album}”, choose Rename in iBroadcast again.", action="none")
            else:
                self._mark(item, "unverified",
                           f"iBroadcast still shows “{got[0]}” in the album “{got[1] or 'No album'}”.", action="send")

    # ---- rename ----

    def rename(self, song_id, new_name, push=True):
        """Rename a song's file, rewrite its title and album tags from the new
        name, and change its iBroadcast track in place."""
        sanitize, _, _ = self.settings()
        with self.index.lock:
            item = self._item(song_id)
            path = item.filepath
            if _int(item.get("missing")) or not path.is_file():
                raise EditError(f"“{path.stem}” isn't in its folder anymore.", "locate")
            stem = sanitize(new_name or "")
            dest = path.with_name(stem + path.suffix)
            if dest != path and dest.exists():
                raise EditError(f"There's already a song called “{stem}” in {path.parent.name}. "
                                "Choose another name.", "rename_again")
            previous = path.stem
            title, album = self._expected(stem)
            if dest != path:
                os.rename(path, dest)
                item.path = str(dest)
            try:
                self._retag(item, title, album)
            except EditError:
                if dest != path:     # leave things as they were
                    os.rename(dest, path)
                    item.path = str(path)
                raise
            item.store()
            self.log(f"library: renamed {previous} -> {stem}")
            if push and item.get("pair_state") == "paired":
                self._mark(item, "sending")
                self.push([item])
            return {"song": self.index.song(item), "previous_name": previous}

    # ---- delete ----

    def delete(self, song_ids):
        """Move each song's file to the Trash, then delete its iBroadcast track
        for good and confirm it is gone. A song whose iBroadcast half fails
        stays listed as failed, with its file already in the Trash."""
        from send2trash import send2trash

        with self.index.lock:
            items, stuck = [], {}
            for song_id in song_ids:
                item = self.index.get(song_id)
                if item is None:
                    continue
                if item.filepath.is_file():
                    try:
                        send2trash(str(item.filepath))
                    except OSError as exc:
                        self.log(f"library: could not trash {item.filepath}: {exc}")
                        stuck[item.id] = {"deleted": False, "action": "show_in_finder",
                                          "error": f"“{item.filepath.stem}” couldn't be moved to the Trash because "
                                                   "another app is using it. Quit that app, then try again."}
                        continue
                    self.log(f"library: moved {item.filepath} to the Trash")
                item["missing"] = 1
                item["ib_state"], item["ib_message"] = "deleting", ""
                item.store()
                items.append(item)
            paired = [i for i in items if _int(i.get("ib_track_id"))]
            paired_ids = {i.id for i in paired}
            results = {}
            if paired:
                try:
                    token = self._token()
                    ids = [_int(i.get("ib_track_id")) for i in paired]
                    self.ib.delete_tracks(ids, token)
                    tracks, _ = self._remote(token)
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
                                        "action": item.get("ib_action") or "retry"}
                else:
                    results[item.id] = {"deleted": True}
                    item.remove(delete=False)
            self.log(f"library: delete {results}")
            return results

    # ---- the Sync view ----

    def sync_view(self, include_track_numbers=False):
        """Every difference between the folders and iBroadcast, by track id.

        Groups and the action each offers:
          tags_out_of_date      the file's tags disagree with its name: fix_tags
          renamed_in_ibroadcast iBroadcast's title or album changed: use_ibroadcast_name
          changed_on_mac        the file's name changed: send
          not_in_ibroadcast     no track paired: upload
          only_in_ibroadcast    a track no file is paired with: delete_remote
          missing               the file is gone: delete
          track_numbers         only the track number differs: send_track_numbers
        The track_numbers group is filled only when include_track_numbers is
        set; otherwise those songs count as matching."""
        token = self._token()
        tracks, albums = self._remote(token)
        md5s = self.ib.library_md5s(token)
        groups = {key: [] for key in ("tags_out_of_date", "renamed_in_ibroadcast", "changed_on_mac",
                                      "track_numbers", "not_in_ibroadcast", "only_in_ibroadcast", "missing")}
        claimed, matching, track_numbers = set(), 0, 0
        with self.index.lock:
            for item in self.index._items():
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
                title, album = self._expected(item.filepath.stem)
                remote = ((row.get("title") or "").strip(), self._album_name(row, albums))
                entry = {**song, "local": {"title": title, "album": album},
                         "tags": {"title": item.title or "", "album": item.album or ""},
                         "remote": {"title": remote[0], "album": remote[1]}}
                if remote[0] != title or (album and remote[1] != album):
                    baseline = (item.get("ib_title"), item.get("ib_album"))
                    if baseline[0] is not None:
                        in_ibroadcast = remote != tuple(baseline)
                    else:            # no record yet: unchanged bytes mean the edit was made there
                        in_ibroadcast = item.get("md5") in md5s
                    groups["renamed_in_ibroadcast" if in_ibroadcast else "changed_on_mac"].append(entry)
                elif (item.title or "") != title or (album and (item.album or "") != album):
                    groups["tags_out_of_date"].append(entry)
                elif _int(item.track) != _int(row.get("track")):
                    track_numbers += 1
                    if include_track_numbers:
                        groups["track_numbers"].append({**entry, "local_track": _int(item.track),
                                                        "remote_track": _int(row.get("track"))})
                    else:
                        matching += 1
                else:
                    matching += 1
                    if item.get("ib_title") is None:
                        item["ib_title"], item["ib_album"] = remote
                        item.store()
        groups["only_in_ibroadcast"] = sorted(
            ({"ib_track_id": tid, "remote": {"title": (row.get("title") or "").strip(),
                                             "album": self._album_name(row, albums)}}
             for tid, row in tracks.items() if tid not in claimed),
            key=lambda e: e["remote"]["title"].casefold())
        counts = {"matching": matching, "track_numbers_only": track_numbers,
                  **{key: len(value) for key, value in groups.items()}}
        counts["to_review"] = sum(counts[k] for k in groups if k != "track_numbers")
        self.last_counts = counts
        return {"counts": counts, "groups": groups}

    def apply(self, action, ids):
        """Resolve Sync view entries. ids are song ids, or track ids for
        delete_remote. Returns {id: outcome}."""
        if action == "delete_remote":
            token = self._token()
            self.ib.delete_tracks(ids, token)
            tracks, _ = self._remote(token)
            return {tid: {"deleted": int(tid) not in tracks} for tid in ids}
        if action == "delete":
            return self.delete(ids)
        outcomes = {}
        with self.index.lock:
            items = [self._item(i) for i in ids]
            if action == "fix_tags":
                for item in items:
                    title, album = self._expected(item.filepath.stem)
                    try:
                        self._retag(item, title, album)
                        item.store()
                        outcomes[item.id] = {"ok": True}
                    except EditError as exc:
                        outcomes[item.id] = {"ok": False, "error": str(exc), "action": exc.action}
            elif action == "use_ibroadcast_name":
                token = self._token()
                tracks, albums = self._remote(token)
                for item in items:
                    row = tracks.get(_int(item.get("ib_track_id"))) or {}
                    name = (row.get("title") or "").strip()
                    if not name:
                        outcomes[item.id] = {"ok": False,
                                             "error": "iBroadcast has no name for this song, so it wasn't renamed."}
                        continue
                    try:
                        self.rename(item.id, name, push=False)
                    except EditError as exc:
                        outcomes[item.id] = {"ok": False, "error": str(exc), "action": exc.action}
                        continue
                    item = self.index.get(item.id)
                    self._mark(item, "synced", "", (name, self._album_name(row, albums)))
                    outcomes[item.id] = {"ok": True}
            elif action in ("send", "send_track_numbers"):
                for item in items:
                    self._mark(item, "sending")
                self.push(items, track_numbers=action == "send_track_numbers")
                outcomes = {}
                for i in items:
                    now = self.index.get(i.id)
                    outcomes[i.id] = {"ok": now.get("ib_state") == "synced",
                                      "error": now.get("ib_message", ""), "action": now.get("ib_action", "")}
            elif action == "upload":
                # Uploading waits for iBroadcast to show each song, which can take
                # minutes, so it runs in the background; each song's state says
                # where it stands, and the list stays usable meanwhile.
                for item in items:
                    self._mark(item, "uploading")
                ids = [item.id for item in items]
                threading.Thread(target=self._upload_ids, args=(ids,), name="magpie-upload", daemon=True).start()
                outcomes = {i: {"started": True} for i in ids}
            else:
                raise EditError("Magpie didn't recognise that action.", "refresh")
        return outcomes

    def _upload_ids(self, ids):
        """Back up unpaired songs, pairing each with the track it becomes.
        Runs without the index lock while it waits for iBroadcast."""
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
        reachable: back up, rename in iBroadcast, or finish deleting."""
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
        """Back up one file now (the Stash button's Back Up Now)."""
        item = self.index.find(path)
        if item is None:
            raise EditError("Magpie can't find that song anymore.", "none")
        self._mark(item, "uploading")
        threading.Thread(target=self._upload_ids, args=([item.id],), name="magpie-upload", daemon=True).start()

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
