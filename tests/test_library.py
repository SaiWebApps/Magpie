#!/usr/bin/env python3
"""The song index: indexing in place, renames and missing files, pairing with
iBroadcast, waveforms, and the editor that changes songs on this Mac and in
iBroadcast.

Needs beets (requirements.txt). Every index lives in a temporary folder, and
BEETSDIR points there before beets reads any config, so neither the user's
Magpie data nor a beets setup is touched. The editor works against the
iBroadcast test account (tests/ibroadcast_login.py): every track a test needs
is a real upload, deleted when the test ends.
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import magpie_ibroadcast  # noqa: E402
import magpie_library  # noqa: E402
import magpie_tags  # noqa: E402
from test_jobs import RUN, TOOLS, ZOO, ServerTestCase, ib_delete, ib_listed, ib_token, ib_tracks, ibroadcast_trash  # noqa: E402

FIXTURE = HERE / "fixtures" / "silence.mp3"

# make test sets this, so these tests can't pass by skipping.
if os.environ.get("MAGPIE_TEST_REQUIRE_LIBRARY") and not magpie_library.AVAILABLE:
    raise RuntimeError(f"MAGPIE_TEST_REQUIRE_LIBRARY is set, but {magpie_library.MISSING_REASON}")

FFMPEG = str(TOOLS["ffmpeg"]) if TOOLS["ffmpeg"].is_file() else (shutil.which("ffmpeg") or str(TOOLS["ffmpeg"]))


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


@unittest.skipUnless(magpie_library.AVAILABLE, magpie_library.MISSING_REASON)
class SongIndexTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="magpie-library-"))
        os.environ["BEETSDIR"] = str(self.tmp / "beets")
        self.music = self.tmp / "music"
        self.music.mkdir()
        from mediafile import MediaFile
        for stem in ("A_One", "B_Two", "C"):
            path = self.music / f"{stem}.mp3"
            shutil.copy(FIXTURE, path)
            tagged = MediaFile(str(path))
            tagged.title = stem             # distinct tags, so distinct checksums
            tagged.save()
        self.index = magpie_library.SongIndex(self.tmp / "db" / "library.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def by_name(self):
        return {s["name"]: s for s in self.index.songs()}

    def test_index_reads_files_without_changing_them(self):
        before = {p.name: md5(p) for p in self.music.iterdir()}
        stats = self.index.scan([self.music])
        self.assertEqual(stats["added"], 3)
        self.assertEqual({p.name: md5(p) for p in self.music.iterdir()}, before)
        songs = self.by_name()
        self.assertEqual(sorted(songs), ["A_One", "B_Two", "C"])
        self.assertEqual(songs["A_One"]["folder"], str(self.music))
        self.assertEqual(songs["A_One"]["pair_state"], "unpaired")

    def test_rename_keeps_the_same_entry(self):
        self.index.scan([self.music])
        old = self.by_name()["B_Two"]
        (self.music / "B_Two.mp3").rename(self.music / "B_Renamed.mp3")
        stats = self.index.scan([self.music])
        self.assertEqual((stats["added"], stats["moved"], stats["songs"]), (0, 1, 3))
        self.assertEqual(self.by_name()["B_Renamed"]["id"], old["id"])

    def test_pairing_skips_a_trashed_only_match_and_pairs_an_active_match(self):
        library = {"tracks": {"map": {"title": 0, "trashed": 1},
                              "101": ["A_One", True], "102": ["B_Two", False]}}
        self.index.scan([self.music])
        self.index.pair(library, set())
        songs = self.by_name()
        self.assertEqual((songs["A_One"]["pair_state"], songs["A_One"]["ib_track_id"]), ("unpaired", 0))
        self.assertEqual((songs["B_Two"]["pair_state"], songs["B_Two"]["ib_track_id"]), ("paired", 102))

    def test_missing_file_stays_listed(self):
        self.index.scan([self.music])
        (self.music / "C.mp3").unlink()
        stats = self.index.scan([self.music])
        self.assertEqual((stats["missing"], stats["songs"]), (1, 3))
        self.assertTrue(self.by_name()["C"]["missing"])

    def test_folder_off_the_list_leaves_the_index_not_the_disk(self):
        self.index.scan([self.music])
        stats = self.index.scan([])
        self.assertEqual((stats["dropped"], stats["songs"]), (3, 0))
        self.assertEqual(len(list(self.music.iterdir())), 3)

    def test_song_reports_artist_and_length(self):
        from mediafile import MediaFile
        tagged = MediaFile(str(self.music / "C.mp3"))
        tagged.artist = "Somebody"
        tagged.save()
        self.index.scan([self.music])
        c = self.by_name()["C"]
        self.assertEqual((c["artist"], c["kind"]), ("Somebody", "audio"))
        self.assertGreater(c["length"], 0)

    def test_waveforms_are_read_once_and_again_when_the_file_changes(self):
        shutil.copy(FIXTURE, self.music / "Clip.mp4")
        self.index.scan([self.music])
        worker = magpie_library.WaveformWorker(self.index, lambda: FFMPEG)
        self.assertEqual(worker.pending(), 3)            # the video has none
        self.assertEqual(worker.run_once(), 3)
        waves = self.index.waveforms()
        self.assertEqual(len(waves), 3)
        bars = [int(b) for b in waves[self.by_name()["C"]["id"]].split(",")]
        self.assertEqual(len(bars), magpie_library.WAVE_BARS)
        self.assertTrue(all(0 <= b <= 100 for b in bars), bars)
        self.assertEqual((worker.pending(), worker.run_once()), (0, 0))
        item = self.index.find(self.music / "C.mp3")
        item["md5"] = "changed"
        item.store()
        self.assertNotIn(item.id, self.index.waveforms())
        self.assertEqual(worker.run_once(), 1)

    def test_an_unreadable_file_is_skipped_until_it_changes(self):
        (self.music / "Broken.mp3").write_bytes(b"this is not audio" * 100)
        self.index.scan([self.music])
        worker = magpie_library.WaveformWorker(self.index, lambda: FFMPEG)
        self.assertEqual((worker.run_once(), worker.pending()), (3, 0))

    def test_no_ffmpeg_yet_reads_nothing(self):
        self.index.scan([self.music])
        worker = magpie_library.WaveformWorker(self.index, lambda: None)
        self.assertEqual((worker.run_once(), worker.pending()), (0, 3))

    def test_the_youtube_link_comes_from_the_comment_tag_or_the_job_list(self):
        from mediafile import MediaFile
        tagged = MediaFile(str(self.music / "A_One.mp3"))
        tagged.comments = "https://music.youtube.com/watch?v=abc123&list=RDabc"
        tagged.save()
        self.index.scan([self.music])
        songs = self.by_name()
        self.assertEqual(songs["A_One"]["source_url"], "https://www.youtube.com/watch?v=abc123")
        self.assertEqual(songs["B_Two"]["source_url"], "")
        filled = self.index.fill_links({str(self.music / "B_Two.mp3"): "https://youtu.be/xyz",
                                        str(self.music / "A_One.mp3"): "https://www.youtube.com/watch?v=other"})
        self.assertEqual(filled, 1)                       # a link a song already has stays
        songs = self.by_name()
        self.assertEqual((songs["A_One"]["source_url"], songs["B_Two"]["source_url"]),
                         ("https://www.youtube.com/watch?v=abc123", "https://www.youtube.com/watch?v=xyz"))


class YouTubeLinkTests(unittest.TestCase):

    def test_links_become_the_videos_watch_link(self):
        link = magpie_library.youtube_link
        self.assertEqual(link("https://www.youtube.com/watch?v=wiImFlFbIzU&list=RDwiImFlFbIzU&start_radio=1"),
                         "https://www.youtube.com/watch?v=wiImFlFbIzU")
        self.assertEqual(link("https://youtu.be/E66Q7Tp9CeI?t=4"), "https://www.youtube.com/watch?v=E66Q7Tp9CeI")
        self.assertEqual(link("https://www.youtube.com/playlist?list=PLx"), "")
        self.assertEqual(link("https://example.com/watch?v=abc"), "")
        self.assertEqual(link("not a link"), "")
        self.assertEqual(link(None), "")


class PeaksTests(unittest.TestCase):

    def test_loudest_of_each_stretch_on_a_0_to_100_scale(self):
        samples = [0, 10, -20, 5, 40, -40, 0, 1]
        self.assertEqual(magpie_library.peaks(samples, 4), [25, 50, 100, 2])

    def test_silence_and_nothing_are_all_zero(self):
        self.assertEqual(magpie_library.peaks([0] * 100, 5), [0] * 5)
        self.assertEqual(magpie_library.peaks([], 3), [0, 0, 0])

    def test_fewer_samples_than_bars(self):
        self.assertEqual(len(magpie_library.peaks([5, -10], 6)), 6)

    def test_real_file_reads_into_the_bar_count(self):
        bars = magpie_library.read_waveform(FIXTURE, FFMPEG)
        self.assertEqual(len(bars), magpie_library.WAVE_BARS)
        self.assertTrue(all(0 <= b <= 100 for b in bars))


@unittest.skipUnless(magpie_library.AVAILABLE, magpie_library.MISSING_REASON)
class LibraryServerTests(ServerTestCase):

    def test_stash_arrives_indexed_and_paired(self):
        server = self.start(ibroadcast=True)
        name = self.sends(f"{RUN}_Lib_Song")
        self.stash(server, ZOO, name)
        deadline = time.time() + 60
        while self.song(server, name)["pair_state"] != "paired" and time.time() < deadline:
            time.sleep(0.5)
        song = [self.song(server, name)]
        status, body = server.call("GET", "/library")
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        self.assertEqual(len(song), 1)
        self.assertEqual(song[0]["pair_state"], "paired")
        self.assertEqual([song[0]["ib_track_id"]], ib_listed(name))
        self.assertEqual(song[0]["folder"], str(self.tmp / "audio"))

    def test_library_needs_the_token(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/library", auth=False)[0], 401)

    def test_stash_inside_a_library_folder_belongs_to_it(self):
        server = self.start()
        inside = self.tmp / "audio" / "Soundtracks"
        inside.mkdir(parents=True)
        _, job = self.create(server, ZOO, "Sub_Song", folder=str(inside))
        self.assertTrue(server.stream("GET", f"/jobs/{job['id']}/events")[-1]["ok"])
        song = self.song(server, "Sub_Song")
        self.assertEqual((song["path"], song["folder"]), (str(inside / "Sub_Song.mp3"), str(self.tmp / "audio")))

    def test_edit_endpoints_refuse_bad_requests(self):
        server = self.start()
        status, body = server.call("POST", "/library/edit", {"id": 99999, "title": "X"})
        self.assertEqual(status, 400)
        self.assertEqual((body["error"], body["action"]), ("That song is no longer in the list.", "refresh"))
        self.assertEqual(server.call("POST", "/library/delete", {"ids": []})[0], 400)
        self.assertEqual(server.call("GET", "/library/sync")[0], 502)   # no iBroadcast login

    def test_move_refuses_what_isnt_a_folder_or_a_song(self):
        server = self.start()
        status, body = server.call("POST", "/library/move", {"id": 1, "folder": str(self.tmp / "nowhere")})
        self.assertEqual((status, body["action"]), (400, "choose_folder"))
        (self.tmp / "audio").mkdir(exist_ok=True)
        status, body = server.call("POST", "/library/move", {"id": 99999, "folder": str(self.tmp / "audio")})
        self.assertEqual((status, body["action"]), (400, "refresh"))

    def test_waveforms_need_the_token_and_list_by_song(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/library/waveforms", auth=False)[0], 401)
        status, body = server.call("GET", "/library/waveforms")
        self.assertEqual(status, 200)
        self.assertEqual(body["waveforms"], {})
        self.assertIsInstance(body["pending"], int)

    def test_moving_into_a_new_folder_adds_it_to_the_list(self):
        server = self.start()
        self.stash(server, ZOO, "Mv_Song")
        song = self.song(server, "Mv_Song")
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        status, body = server.call("POST", "/library/move", {"id": song["id"], "folder": str(elsewhere)})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["song"]["id"], body["song"]["path"], body["previous_folder"]),
                         (song["id"], str(elsewhere / "Mv_Song.mp3"), str(self.tmp / "audio")))
        self.assertTrue((elsewhere / "Mv_Song.mp3").is_file())
        self.assertFalse((self.tmp / "audio" / "Mv_Song.mp3").exists())
        folders = [f["path"] for f in server.call("GET", "/folders")[1]["folders"]]
        self.assertIn(str(elsewhere), folders)

    def song(self, server, name, seconds=30):
        """The song once the library lists it: a new file is indexed a moment after it's saved."""
        deadline = time.time() + seconds
        while True:
            found = [s for s in server.call("GET", "/library")[1]["songs"] if s["name"] == name]
            if found or time.time() > deadline:
                self.assertEqual(len(found), 1, f"the library lists {len(found)} songs named {name!r}")
                return found[0]
            time.sleep(0.2)

    def test_activity_tracks_moves_and_deletes_and_undoes_them_newest_first(self):
        server = self.start()          # no iBroadcast: nothing is paired, so nothing reaches it
        self.stash(server, ZOO, "Act_Song")
        song = self.song(server, "Act_Song")
        self.assertEqual(song["source_url"], ZOO)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        status, moved = server.call("POST", "/activity", {"kind": "move", "ids": [song["id"]],
                                                          "folder": str(elsewhere), "wait": True})
        self.assertEqual((status, moved["state"], moved["done"], moved["undo"], moved["names"]),
                         (200, "done", 1, "ready", ["Act_Song"]))
        status, deleted = server.call("POST", "/activity", {"kind": "delete", "ids": [song["id"]], "wait": True})
        self.assertEqual((status, deleted["state"], deleted["undo"]), (200, "done", "ready"))
        self.assertFalse((elsewhere / "Act_Song.mp3").exists())
        self.assertFalse((self.tmp / "Trash").exists())
        self.assertEqual(server.call("GET", "/library")[1]["songs"], [])

        status, undone = server.call("POST", "/activity/undo", {"wait": True})
        self.assertEqual((status, undone["id"], undone["undo"]), (200, deleted["id"], "done"))
        self.assertTrue((elsewhere / "Act_Song.mp3").is_file())
        back = self.song(server, "Act_Song")
        self.assertEqual((back["id"], back["source_url"]), (song["id"], song["source_url"]))
        status, undone = server.call("POST", "/activity/undo", {"wait": True})
        self.assertEqual((status, undone["id"], undone["undo"]), (200, moved["id"], "done"))
        self.assertTrue((self.tmp / "audio" / "Act_Song.mp3").is_file())
        self.assertEqual(server.call("POST", "/activity/undo", {})[0], 400)

        entries = server.call("GET", "/activity")[1]["entries"]
        self.assertEqual([e["kind"] for e in entries], ["delete", "move", "download"])
        self.assertEqual((entries[2]["state"], entries[2]["names"]), ("done", ["Act_Song"]))
        self.assertEqual(server.call("GET", "/activity", auth=False)[0], 401)

    def test_activity_refuses_what_it_cant_run_and_reports_failures(self):
        server = self.start()
        self.assertEqual(server.call("POST", "/activity", {"kind": "rename"})[0], 400)
        self.assertEqual(server.call("POST", "/activity", {"kind": "move", "ids": ["1"], "folder": "/"})[0], 400)
        status, entry = server.call("POST", "/activity", {"kind": "move", "ids": [99999],
                                                          "folder": str(self.tmp), "wait": True})
        self.assertEqual((status, entry["state"], entry["error"], entry["undo"]),
                         (200, "failed", "That song is no longer in the list.", ""))
        self.assertEqual(server.call("POST", "/activity/retry", {"id": entry["id"]})[0], 202)
        self.assertEqual(server.call("POST", "/settings", {"ibroadcast_delete_when": "trash"})[1]["ibroadcast_delete_when"], "trash")
        self.assertEqual(server.call("POST", "/settings", {"ibroadcast_delete_when": "never"})[1]["ibroadcast_delete_when"], "trash")


# ---- the editor, against the real iBroadcast account ----

ALBUM_TITLE = [{"field": "album"}, {"text": "_"}, {"field": "title"}]
# The one artist these tests file songs under, so iBroadcast keeps at most this
# one artist from them.
ARTIST = "MagpieTest"


def remote(tid, trashed=False, *, library=None):
    """A track as iBroadcast shows it now: title, album, artist, track number,
    plays and whether it's in the trash; None when it's gone. iBroadcast lists
    a trashed track in its trash, and not always among its tracks too."""
    if library is None:
        library = magpie_ibroadcast.fetch_library(ib_token())
    tracks, albums, artists, trash = (magpie_ibroadcast.decode_table(library.get(name))
                                      for name in ("tracks", "albums", "artists", "trash"))
    in_trash = {int(t) for row in trash.values() for t in (row.get("tracks") or [])}
    row = tracks.get(tid)
    if row is None and tid in in_trash:
        row = {"trashed": True}
    if row is None or ((row.get("trashed") or tid in in_trash) and not trashed):
        return None
    return {"title": (row.get("title") or "").strip(),
            "album": ((albums.get(row.get("album_id") or 0) or {}).get("name") or "").strip(),
            "artist": ((artists.get(row.get("artist_id") or 0) or {}).get("name") or "").strip(),
            "track": row.get("track"), "plays": row.get("plays"), "trashed": bool(row.get("trashed") or tid in in_trash)}


def names_in(table):
    library = magpie_ibroadcast.fetch_library(ib_token())
    return {(row.get("name") or "").strip() for row in magpie_ibroadcast.decode_table(library.get(table)).values()}


@ibroadcast_trash()
def delete_track(tid):
    if remote(tid, trashed=True) is not None:
        magpie_ibroadcast.delete_tracks([tid], ib_token())
        print(f"\n  iBroadcast: deleted track {tid}", end="")


def never_renew(token):
    raise magpie_ibroadcast.IBroadcastError(magpie_ibroadcast.EXPIRED, "connect_ibroadcast",
                                            "a test never renews its copy of the login")


@unittest.skipUnless(magpie_library.AVAILABLE, magpie_library.MISSING_REASON)
class EditorTests(unittest.TestCase):

    def setUp(self):
        import send2trash
        import magpie_server
        self._sent_tids = []
        self._sent_titles = []
        self.addCleanup(self._cleanup_sent)
        self.tmp = Path(tempfile.mkdtemp(prefix="magpie-editor-"))
        os.environ["BEETSDIR"] = str(self.tmp / "beets")
        self.music, self.trash, self.elsewhere = self.tmp / "music", self.tmp / "Trash", self.tmp / "elsewhere"
        for folder in (self.music, self.trash, self.elsewhere):
            folder.mkdir()
        # Never the user's real Trash.
        self.saved_trash = send2trash.send2trash
        send2trash.send2trash = lambda path: shutil.move(path, self.trash / Path(path).name)
        # The editor uses its own copy of the test login, which it never
        # renews (see isolated_server.py), and its own record of what it sent.
        self.saved_ib = {name: getattr(magpie_ibroadcast, name)
                         for name in ("TOKEN_PATH", "SENT_PATH", "NAMES_PATH", "refresh_token")}
        magpie_ibroadcast.TOKEN_PATH = self.tmp / "ibroadcast-token.json"
        magpie_ibroadcast.SENT_PATH = self.tmp / "ibroadcast-sent.json"
        magpie_ibroadcast.NAMES_PATH = self.tmp / "ibroadcast-names.json"
        magpie_ibroadcast.refresh_token = never_renew
        self.login(ib_token())
        self.index = magpie_library.SongIndex(self.tmp / "db" / "library.db")
        self.rule = [{"field": "title"}]
        self.editor = magpie_library.LibraryEditor(
            self.index, magpie_ibroadcast, magpie_tags, ffmpeg=lambda: FFMPEG,
            name_for=lambda record: magpie_server.file_name(self.rule, record),
            audio_dir=lambda: self.music)

    def tearDown(self):
        import send2trash
        send2trash.send2trash = self.saved_trash
        for name, value in self.saved_ib.items():
            setattr(magpie_ibroadcast, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, token):
        magpie_ibroadcast.TOKEN_PATH.write_text(json.dumps(token))

    def song_file(self, name, album="", artist="", track=0, folder=None):
        """A one-second silent song titled MagpieTest_<run>_<name>, which is
        also its file name, as iBroadcast needs to recognise an upload."""
        stem = f"{RUN}_{name}"
        path = (folder or self.music) / f"{stem}.mp3"
        shutil.copy(FIXTURE, path)
        tags = {key: value for key, value in (("title", stem), ("album", album), ("artist", artist),
                                              ("track", track)) if value}
        self.assertTrue(magpie_tags.set_tags(path, tags, FFMPEG))
        return path

    def _cleanup_sent(self):
        """Delete every track this test uploaded in one batched lock + API call."""
        if not self._sent_tids and not self._sent_titles:
            return
        with ibroadcast_trash():
            token = ib_token()
            library = magpie_ibroadcast.fetch_library(token)
            tracks = magpie_ibroadcast.decode_table(library.get("tracks"))
            in_trash = set(magpie_ibroadcast.decode_table(library.get("trash")))
            ids = {tid for tid in self._sent_tids if tid in tracks or tid in in_trash}
            if self._sent_titles:
                wanted = set(self._sent_titles)
                for tid, row in tracks.items():
                    if (row.get("title") or "").strip() in wanted:
                        ids.add(tid)
            if ids:
                ordered = sorted(ids)
                magpie_ibroadcast.delete_tracks(ordered, token)
                print(f"\n  iBroadcast: deleted track {', '.join(map(str, ordered))}", end="")

    def sent(self, path):
        """Upload a file as its own iBroadcast track. Returns the track id; the
        track is deleted when the test ends, whatever happens on the way."""
        self._sent_titles.append(path.stem)
        found = {}
        status, detail, _ = magpie_ibroadcast.backup([path], track_ids=found)
        self.assertEqual(status, "confirmed", detail)
        self.assertIn(str(path), found, "iBroadcast listed the upload, but Magpie found no track id for it")
        tid = found[str(path)]
        self._sent_tids.append(tid)
        print(f"\n  iBroadcast: {path.stem} is track {tid}", end="")
        return tid

    def paired(self, path, tid):
        self.index.scan([self.music])
        item = self.index.find(path)
        item["ib_track_id"], item["pair_state"] = tid, "paired"
        item.store()
        return item

    def tags(self, path):
        from mediafile import MediaFile
        tagged = MediaFile(str(path))
        return tagged.title, tagged.album

    def settled(self, song_id, seconds=300):
        """The song once a backup running in the background has finished."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            song = self.index.song(self.index.get(song_id))
            if song["ib_state"] not in ("uploading", "sending"):
                return song
            time.sleep(1)
        self.fail(f"song {song_id} was still being backed up after {seconds}s")

    def only_in_ibroadcast(self):
        return [e["ib_track_id"] for e in self.editor.sync_view()["groups"]["only_in_ibroadcast"]]

    # ---- pairing a song with its track ----

    def folder(self, name):
        path = self.tmp / name
        path.mkdir(exist_ok=True)
        return path

    def renamed_there(self, tid, title):
        """Change a track's title in iBroadcast, with the request its own editor sends."""
        magpie_ibroadcast.update_tracks([{"file_id": tid, "title": title}], ib_token())

    def in_checksum_list(self, *paths, seconds=300):
        """Wait until iBroadcast's checksum list shows these files, which it
        does a little after its library lists them."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            listed = magpie_ibroadcast.library_md5s(ib_token())
            if all(md5(p) in listed for p in paths):
                return
            time.sleep(5)
        self.fail(f"iBroadcast's checksum list didn't show {[p.name for p in paths]} within {seconds}s")

    def pair_now(self, exclude=()):
        token = ib_token()
        return self.index.pair(magpie_ibroadcast.fetch_library(token), magpie_ibroadcast.library_md5s(token),
                               exclude=exclude)

    def by_name(self):
        return {s["name"]: s for s in self.index.songs()}

    def test_pairing_by_checksum_then_size_then_title_and_never_twice(self):
        # B's size is its own, so "checksum + size" can only mean B's track
        # while other tests' songs are in iBroadcast too.
        a = self.song_file("A_One")
        b = self.song_file("B_Two", album=f"{RUN} an album no other test's song has")
        c = self.song_file("C")
        ta, tb = self.sent(a), self.sent(b)
        self.renamed_there(tb, f"{RUN}_B_Two edited in iBroadcast")
        # C's track has C's title and other bytes; so does one in the trash.
        tc = self.sent(self.song_file("C", album=f"{RUN} Elsewhere", folder=self.elsewhere))
        trashed = self.sent(self.song_file("C", album=f"{RUN} Trashed", folder=self.folder("trashed")))
        only = self.song_file("Trash_Only")
        only_tid = self.sent(self.song_file("Trash_Only", album=f"{RUN} Different bytes", folder=self.elsewhere))
        self.assertEqual(ib_tracks(only.stem), [only_tid], "expected exactly one live track with this title")
        token = ib_token()
        self.in_checksum_list(a, b)
        with ibroadcast_trash():
            print("\nChecking live pairing with exclusive access to the iBroadcast test trash.", flush=True)
            magpie_ibroadcast.trash_tracks([trashed, only_tid], token)
            self.index.scan([self.music])
            checksums = magpie_ibroadcast.library_md5s(token)
            library = magpie_ibroadcast.fetch_library(token)
            for tid in (trashed, only_tid):
                entry = remote(tid, trashed=True, library=library)
                self.assertIsNotNone(entry, f"track {tid} vanished before pairing")
                self.assertTrue(entry["trashed"], f"track {tid} is still active")
            counts = self.index.pair(library, checksums)
        songs = self.by_name()
        self.assertEqual(songs[a.stem]["ib_track_id"], ta)    # checksum + title + size
        self.assertEqual(songs[b.stem]["ib_track_id"], tb)    # checksum + size alone
        self.assertEqual(songs[c.stem]["ib_track_id"], tc)    # title alone; the trashed one ignored
        self.assertEqual((songs[only.stem]["pair_state"], songs[only.stem]["ib_track_id"]), ("unpaired", 0))
        self.assertEqual(counts["paired"], 3)
        print(f"\nLive pairing: track {only_tid} was in the trash and its only local match stayed unpaired; "
              f"the active same-title track {tc} paired while trashed track {trashed} was ignored.", flush=True)

    def test_videos_are_listed_but_never_paired(self):
        clip = self.music / f"{RUN}_Clip.mp4"
        shutil.copy(FIXTURE, clip)
        self.sent(self.song_file("Clip", folder=self.elsewhere))   # a track with the video's name
        self.index.scan([self.music])
        counts = self.pair_now()
        song = self.by_name()[clip.stem]
        self.assertEqual((song["kind"], song["pair_state"]), ("video", "unpaired"))
        self.assertEqual((counts["videos"], counts["songs"]), (1, 0))

    def test_loose_title_match_pairs_only_a_unique_candidate(self):
        a, b = self.song_file("A_One"), self.song_file("B_Two")
        ta = self.sent(self.song_file("A_One", album=f"{RUN} There", folder=self.elsewhere))
        self.renamed_there(ta, a.stem.lower())                     # A_One in other letters: one candidate
        for side, title in (("lower", b.stem.lower()), ("in capitals", b.stem.upper())):
            tid = self.sent(self.song_file("B_Two", album=f"{RUN} {side}", folder=self.folder(side)))
            self.renamed_there(tid, title)                         # B_Two has two: neither is taken
        self.index.scan([self.music])
        self.pair_now()
        songs = self.by_name()
        self.assertEqual(songs[a.stem]["ib_track_id"], ta)
        self.assertEqual(songs[b.stem]["pair_state"], "unpaired")

    def test_pairing_never_takes_a_track_waiting_for_undo(self):
        c = self.song_file("C")
        tc = self.sent(self.song_file("C", album=f"{RUN} Elsewhere", folder=self.elsewhere))
        self.index.scan([self.music])
        self.pair_now(exclude={tc})
        self.assertEqual(self.by_name()[c.stem]["pair_state"], "unpaired")

    def test_edit_writes_the_file_names_it_by_the_rule_and_edits_the_track_in_place(self):
        old, new = f"{RUN} Old", f"{RUN} New"
        path = self.song_file("Rude", album=old)
        tid = self.sent(path)
        self.sent(self.song_file("Other_Album", album=new, folder=self.elsewhere))   # an album iBroadcast has
        item = self.paired(path, tid)
        before = remote(tid)
        self.rule[:] = ALBUM_TITLE
        result = self.editor.edit(item.id, path.stem, "", new)
        renamed = self.music / f"{new}_{path.stem}.mp3"
        self.assertFalse(path.exists())
        self.assertEqual(self.tags(renamed), (path.stem, new))
        self.assertEqual(result["previous"], {"title": path.stem, "artist": "", "album": old})
        after = remote(tid)
        self.assertEqual((after["title"], after["album"], after["plays"]), (path.stem, new, before["plays"]))
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "synced")
        # Undo is an edit back to the previous details.
        self.editor.edit(item.id, **result["previous"])
        self.assertEqual(self.tags(self.music / f"{old}_{path.stem}.mp3"), (path.stem, old))
        self.assertEqual(remote(tid)["album"], old)

    def test_an_edit_onto_an_existing_name_changes_nothing(self):
        a = self.song_file("Alpha")
        self.song_file("Beta")
        self.index.scan([self.music])
        item = self.index.find(a)
        before = self.tags(a)
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.edit(item.id, f"{RUN}_Beta", "", "")
        self.assertEqual(caught.exception.action, "edit_again")
        self.assertTrue(a.exists())
        self.assertEqual(self.tags(a), before)

    def test_a_song_needs_a_title(self):
        path = self.song_file("Named")
        self.index.scan([self.music])
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.edit(self.index.find(path).id, "  ", ARTIST, "")
        self.assertEqual(caught.exception.action, "edit_again")
        self.assertTrue(path.exists())

    def test_move_keeps_the_song_its_details_and_its_track(self):
        path = self.song_file("Moved", album=f"{RUN} Dune")
        tid = self.sent(path)
        item = self.paired(path, tid)
        before = md5(path)
        sub = self.music / "Soundtracks"
        sub.mkdir()
        result = self.editor.move(item.id, sub, self.music)
        moved = sub / path.name
        self.assertFalse(path.exists())
        self.assertEqual(md5(moved), before)
        self.assertEqual(result["previous_folder"], str(self.music))
        song = self.index.song(self.index.get(item.id))
        self.assertEqual((song["path"], song["folder"], song["ib_track_id"]), (str(moved), str(self.music), tid))
        self.assertEqual(remote(tid)["title"], path.stem)          # iBroadcast has nothing to change
        self.assertEqual(self.index.scan([self.music])["songs"], 1)
        self.editor.move(item.id, self.music, self.music)          # undo is a move back
        self.assertTrue(path.exists())

    def test_move_onto_an_existing_name_changes_nothing(self):
        path = self.song_file("Same_Name")
        shutil.copy(FIXTURE, self.elsewhere / path.name)
        self.index.scan([self.music])
        item = self.index.find(path)
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.move(item.id, self.elsewhere, self.elsewhere)
        self.assertEqual(caught.exception.action, "none")
        self.assertTrue(path.exists())
        self.assertEqual(self.index.song(self.index.get(item.id))["path"], str(path))

    def held_file(self, name):
        hold = self.music / magpie_library.HOLD_FOLDER
        for place in (hold.iterdir() if hold.is_dir() else []):
            if (place / name).is_file():
                return place / name
        return None

    def test_delete_holds_the_file_and_deletes_the_track_and_undo_uploads_it_again(self):
        path = self.song_file("Farewell", album=f"{RUN} AC")
        tid = self.sent(path)
        item = self.paired(path, tid)
        item["source_url"] = ZOO
        item.store()
        held = []
        with ibroadcast_trash():
            result = self.editor.delete([item.id], on_held=held.append)
        self.assertTrue(result[item.id]["deleted"])
        record = result[item.id]["record"]
        self.assertEqual(held, [record])
        self.assertFalse(path.exists())
        self.assertEqual(Path(record["held"]), self.held_file(path.name))
        self.assertEqual(list(self.trash.iterdir()), [])          # not in the Trash until the wait ends
        self.assertIsNone(remote(tid, trashed=True))               # deleted for good
        self.assertIsNone(self.index.get(item.id))
        self.assertEqual(self.index.scan([self.music])["songs"], 0)   # the hidden folder isn't listed

        self._sent_titles.append(path.stem)                        # the copy Undo uploads
        self.assertEqual(self.editor.restore([record]), {0: {"ok": True}})
        self.assertTrue(path.is_file())
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["source_url"], song["ib_state"]), (ZOO, "uploading"))
        song = self.settled(song["id"])
        self.assertEqual((song["ib_state"], song["pair_state"]), ("synced", "paired"))
        self.assertNotEqual(song["ib_track_id"], tid)
        self.assertEqual(remote(song["ib_track_id"])["title"], path.stem)

    def test_deleting_for_good_empties_the_whole_trash(self):
        """iBroadcast has no way to delete one track for good, so deleting
        one empties the trash; the Settings window says so."""
        other = self.sent(self.song_file("Also_In_Trash", folder=self.elsewhere))
        gone = self.sent(self.song_file("Deleted_For_Good", folder=self.folder("other")))
        with ibroadcast_trash():
            magpie_ibroadcast.trash_tracks([other], ib_token())
            self.assertTrue(remote(other, trashed=True)["trashed"])
            magpie_ibroadcast.delete_tracks([gone], ib_token())
            self.assertIsNone(remote(gone, trashed=True))
            self.assertIsNone(remote(other, trashed=True))

    def test_the_end_of_the_wait_leaves_a_trashed_track_in_the_trash(self):
        path = self.song_file("Stays_Trashed", album=f"{RUN} Bin")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.editor.delete_when = lambda: "trash"
        with ibroadcast_trash():
            record = self.editor.delete([item.id])[item.id]["record"]
            self.editor.purge([record])
            self.assertTrue(remote(tid, trashed=True)["trashed"])
        self.assertTrue((self.trash / path.name).is_file())

    def test_delete_to_ibroadcasts_trash_and_undo_brings_back_the_same_track(self):
        path = self.song_file("SnowPlane", album=f"{RUN} Bond")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.editor.delete_when = lambda: "trash"
        with ibroadcast_trash():
            record = self.editor.delete([item.id])[item.id]["record"]
            self.assertTrue(remote(tid, trashed=True)["trashed"])
            self.assertNotIn(tid, self.only_in_ibroadcast())
            self.assertEqual(self.editor.restore([record]), {0: {"ok": True}})
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["ib_track_id"], song["pair_state"], song["ib_state"]), (tid, "paired", "synced"))
        self.assertFalse(remote(tid)["trashed"])

    def test_delete_after_30_days_leaves_the_track_until_the_end(self):
        path = self.song_file("Spice", album=f"{RUN} Dune")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.editor.delete_when = lambda: "later"
        record = self.editor.delete([item.id])[item.id]["record"]
        self.assertFalse(remote(tid)["trashed"])
        self.editor.held_tracks = lambda: {tid}
        self.assertNotIn(tid, self.only_in_ibroadcast())
        with ibroadcast_trash():
            self.editor.purge([record])
        self.assertIsNone(remote(tid, trashed=True))
        self.assertTrue((self.trash / path.name).is_file())
        self.assertIsNone(self.held_file(path.name))
        self.assertFalse(magpie_library.LibraryEditor.undoable(dict(record, held="", ib="now")))

    def test_undo_of_a_wait_pairs_the_same_track_again(self):
        path = self.song_file("Venice", album=f"{RUN} AC")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.editor.delete_when = lambda: "later"
        record = self.editor.delete([item.id])[item.id]["record"]
        self.assertEqual(self.editor.restore([record]), {0: {"ok": True}})
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["ib_track_id"], song["pair_state"]), (tid, "paired"))
        self.assertEqual(ib_tracks(path.stem), [tid])

    def test_undo_never_overwrites_a_new_file_with_the_same_name(self):
        path = self.song_file("Same")
        item = self.paired(path, self.sent(path))
        with ibroadcast_trash():
            record = self.editor.delete([item.id])[item.id]["record"]
        shutil.copy(FIXTURE, path)
        outcome = self.editor.restore([record])[0]
        self.assertFalse(outcome["ok"])
        self.assertTrue(self.held_file(path.name).is_file())

    def test_deleting_a_track_only_in_ibroadcast_follows_the_setting(self):
        path = self.song_file("Trash_Me", folder=self.elsewhere)
        tid = self.sent(path)
        self.editor.delete_when = lambda: "trash"
        with ibroadcast_trash():
            result = self.editor.apply("delete_remote", [tid])
            self.assertTrue(result[tid]["deleted"])
            self.assertEqual(result[tid]["record"]["name"], path.stem)
            self.assertTrue(remote(tid, trashed=True)["trashed"])
            self.assertEqual(self.editor.restore([result[tid]["record"]]), {0: {"ok": True}})
        self.assertFalse(remote(tid)["trashed"])

    def test_delete_with_ibroadcast_left_alone_keeps_the_track(self):
        path = self.song_file("Keep_Online", album=f"{RUN} Keep")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.editor.delete_remote = lambda: False
        self.assertTrue(self.editor.delete([item.id])[item.id]["deleted"])
        self.assertTrue(self.held_file(path.name).is_file())
        self.assertFalse(remote(tid)["trashed"])
        self.assertIn(tid, self.only_in_ibroadcast())

    def refused_login(self):
        """A login iBroadcast refuses, until the test puts the real one back."""
        self.login({"access_token": "not-a-login", "token_type": "Bearer", "expires_at": time.time() + 3600})

    def test_delete_whose_ibroadcast_half_fails_stays_listed_and_retries(self):
        path = self.song_file("Keep_Trying")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.refused_login()
        result = self.editor.delete([item.id])
        self.assertFalse(result[item.id]["deleted"])
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "failed")
        self.assertTrue(self.held_file(path.name).is_file())    # can be put back
        self.assertIsNotNone(remote(tid))
        self.login(ib_token())
        with ibroadcast_trash():
            self.assertTrue(self.editor.delete([item.id])[item.id]["deleted"])
        self.assertIsNone(remote(tid, trashed=True))

    def test_undo_of_a_delete_that_never_reached_ibroadcast_keeps_the_track(self):
        path = self.song_file("Half_Done")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.refused_login()
        record = self.editor.delete([item.id])[item.id]["record"]
        self.login(ib_token())
        self.assertEqual(self.editor.restore([record]), {0: {"ok": True}})
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["ib_track_id"], song["missing"]), (tid, False))
        self.assertEqual(ib_tracks(path.stem), [tid])            # never uploaded a second copy

    def test_download_names_by_the_rule_and_tags_from_ibroadcast(self):
        from mediafile import MediaFile
        album = f"{RUN} Remote"
        source = self.song_file("Remote_Song", album=album, artist=ARTIST, track=4, folder=self.elsewhere)
        tid = self.sent(source)
        self.rule[:] = ALBUM_TITLE
        self.assertEqual(self.editor.apply("download", [tid]), {tid: {"ok": True}})
        path = self.music / f"{album}_{source.stem}.mp3"
        self.assertTrue(path.is_file())
        tagged = MediaFile(str(path))
        self.assertEqual((tagged.title, tagged.artist, tagged.album, tagged.track), (source.stem, ARTIST, album, 4))
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["ib_track_id"], song["pair_state"], song["ib_state"]), (tid, "paired", "synced"))
        self.assertNotIn(tid, self.only_in_ibroadcast())
        self.assertFalse(self.editor.apply("download", [tid])[tid]["ok"])

    def test_artist_is_written_to_the_file_and_moved_in_ibroadcast(self):
        from mediafile import MediaFile
        self.sent(self.song_file("Other_Artist", artist=ARTIST, folder=self.elsewhere))   # an artist iBroadcast has
        path = self.song_file("Blue", album=f"{RUN} Jazz")
        tid = self.sent(path)
        item = self.paired(path, tid)
        result = self.editor.edit(item.id, path.stem, ARTIST, "")
        self.assertEqual(MediaFile(str(path)).artist, ARTIST)
        self.assertEqual(result["previous"]["artist"], "")
        self.assertEqual((result["song"]["artist"], result["song"]["ib_state"]), (ARTIST, "synced"))
        after = remote(tid)
        self.assertEqual((after["artist"], after["album"]), (ARTIST, f"{RUN} Jazz"))   # an empty album leaves iBroadcast's

    def kept_after(self, table, name):
        """Report whether iBroadcast still has an artist or album no track uses."""
        time.sleep(5)
        kept = name in names_in(table)
        print(f"\n  iBroadcast {'KEPT' if kept else 'removed'} the empty {table[:-1]} “{name}”", end="")

    def test_a_new_artist_is_created_in_ibroadcast(self):
        """iBroadcast keeps an artist after its last track goes, and Magpie has
        no request that deletes one, so this one name serves every run: the
        first run creates it, and later runs file the song under it."""
        artist = f"{ARTIST} New"
        existed = artist in names_in("artists")
        if existed:
            print(f"\n  iBroadcast already has the artist “{artist}”, so this run moves the song to it", end="")
        path = self.song_file("Green", album=f"{RUN} Jazz")
        tid = self.sent(path)
        item = self.paired(path, tid)
        song = self.editor.edit(item.id, path.stem, artist, "")["song"]
        self.assertEqual((song["artist"], song["ib_state"]), (artist, "synced"))
        self.assertEqual(remote(tid)["artist"], artist)

    def test_new_album_is_created_in_ibroadcast(self):
        album = f"{RUN} Brand New"
        self.addCleanup(self.kept_after, "albums", album)
        path = self.song_file("Album_Song", album=f"{RUN} Old")
        tid = self.sent(path)
        item = self.paired(path, tid)
        self.assertNotIn(album, names_in("albums"))
        self.editor.edit(item.id, path.stem, "", album)
        after = remote(tid)
        self.assertEqual((after["title"], after["album"]), (path.stem, album))
        self.assertEqual(self.tags(path), (path.stem, album))
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "synced")

    def test_editing_a_song_not_in_ibroadcast_backs_it_up(self):
        path = self.song_file("Local_Only")
        self.addCleanup(ib_delete, path.stem)
        self.index.scan([self.music])
        item = self.index.find(path)
        song = self.editor.edit(item.id, path.stem, ARTIST, "")["song"]
        self.assertEqual(song["ib_state"], "uploading")
        song = self.settled(item.id)
        self.assertEqual((song["ib_state"], song["pair_state"]), ("synced", "paired"))
        self.assertEqual(remote(song["ib_track_id"])["artist"], ARTIST)

    def test_editing_a_video_renames_it_and_leaves_its_contents_alone(self):
        clip = self.music / f"{RUN}_Clip.mp4"
        shutil.copy(FIXTURE, clip)
        before = md5(clip)
        self.index.scan([self.music])
        item = self.index.find(clip)
        song = self.editor.edit(item.id, f"{RUN} Clip Renamed", "", "")["song"]
        self.assertEqual(md5(self.music / f"{RUN} Clip Renamed.mp4"), before)
        self.assertEqual((song["name"], song["title"]), (f"{RUN} Clip Renamed", f"{RUN} Clip Renamed"))
        self.assertNotIn(song["id"], [e["id"] for e in self.editor.sync_view()["groups"]["not_in_ibroadcast"]])

    def test_sync_view_compares_the_files_details_with_ibroadcast(self):
        same = self.song_file("WormRide", album=f"{RUN} Dune")
        own_album = self.song_file("Mix_Song", album=f"{RUN} Real Album")   # the name says nothing about the album
        renamed_there = self.song_file("Old", album=f"{RUN} Bond")
        changed_here = self.song_file("Chase", album=f"{RUN} AC4")
        unpaired = self.song_file("Espresso")
        numbered = self.song_file("Theme", album=f"{RUN} DX", track=12)
        online = self.song_file("Only_Online", folder=self.elsewhere)
        tids = {path: self.sent(path) for path in (same, own_album, renamed_there, changed_here, numbered, online)}
        # Renamed in iBroadcast, with the request its own editor sends.
        magpie_ibroadcast.update_tracks([{"file_id": tids[renamed_there], "title": f"{RUN}_New"}], ib_token())
        # Changed on this Mac after it was sent; track numbers aren't compared.
        self.assertTrue(magpie_tags.set_tags(changed_here, {"album": f"{RUN} AC"}, FFMPEG))
        self.assertTrue(magpie_tags.set_tags(numbered, {"track": ""}, FFMPEG))
        for path in (same, own_album, renamed_there, changed_here, numbered):
            self.paired(path, tids[path])
        self.index.scan([self.music])
        # An unchanged file is how the view tells an edit made in iBroadcast;
        # iBroadcast's checksum list shows a new upload a little after its library does.
        deadline = time.time() + 300
        while md5(renamed_there) not in magpie_ibroadcast.library_md5s(ib_token()) and time.time() < deadline:
            time.sleep(5)

        mine = {p.stem for p in (same, own_album, renamed_there, changed_here, unpaired, numbered)}
        ours = set(tids.values())

        def groups():
            view = self.editor.sync_view()["groups"]
            return {group: sorted(e["name"] if "name" in e else e["remote"]["title"] for e in entries
                                  if e.get("name") in mine or e.get("ib_track_id") in ours)
                    for group, entries in view.items()}

        found = groups()
        self.assertEqual(found["renamed_in_ibroadcast"], [renamed_there.stem])
        self.assertEqual(found["changed_on_mac"], [changed_here.stem])
        self.assertEqual(found["not_in_ibroadcast"], [unpaired.stem])
        self.assertEqual(found["only_in_ibroadcast"], [online.stem])
        self.assertEqual(found["missing"], [])

        ids = {song["name"]: song["id"] for song in self.index.songs()}
        self.editor.apply("use_ibroadcast", [ids[renamed_there.stem]])
        self.editor.apply("send", [ids[changed_here.stem]])
        self.assertEqual(self.tags(self.music / f"{RUN}_New.mp3"), (f"{RUN}_New", f"{RUN} Bond"))
        self.assertEqual(remote(tids[changed_here])["album"], f"{RUN} AC")
        mine |= {f"{RUN}_New"}
        found = groups()
        self.assertEqual((found["renamed_in_ibroadcast"], found["changed_on_mac"]), ([], []))
