#!/usr/bin/env python3
"""The song index: indexing in place, renames and missing files, pairing with
iBroadcast, and a stash arriving already paired.

Needs beets (requirements.txt); skipped without it. Every index lives in a
temporary folder, and BEETSDIR points there before beets reads any config,
so neither the user's Magpie data nor a beets setup is touched.
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import magpie_library  # noqa: E402
import magpie_tools  # noqa: E402
from test_jobs import ServerTestCase  # noqa: E402

FIXTURE = HERE / "fixtures" / "silence.mp3"

# CI sets this where it installed requirements.txt, so these tests can't pass
# there by skipping.
if os.environ.get("MAGPIE_TEST_REQUIRE_LIBRARY") and not magpie_library.AVAILABLE:
    raise RuntimeError(f"MAGPIE_TEST_REQUIRE_LIBRARY is set, but {magpie_library.MISSING_REASON}")

# MAGPIE_TEST_BIN names a folder of Magpie's bundled tools (CI's tools job);
# then the waveform test runs on its ffmpeg and must not skip.
TEST_BIN = os.environ.get("MAGPIE_TEST_BIN")
FFMPEG = str(magpie_tools.tool_paths(TEST_BIN)["ffmpeg"]) if TEST_BIN else shutil.which("ffmpeg")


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

    def test_pairing_checksum_then_size_then_title_and_never_twice(self):
        self.index.scan([self.music])
        a, b = self.music / "A_One.mp3", self.music / "B_Two.mp3"
        library = {"tracks": {
            "map": {"title": 0, "size": 1, "trashed": 2, "artists_additional_map": {"x": 0}},
            "201": ["A_One", a.stat().st_size, False],
            "202": ["B_Two edited in iBroadcast", b.stat().st_size, False],
            "203": ["C", 999, False],
            "204": ["A_One", a.stat().st_size, False],
            "205": ["C", 999, True],
        }}
        counts = self.index.pair(library, {md5(a), md5(b)})
        songs = self.by_name()
        self.assertEqual(songs["A_One"]["ib_track_id"], 201)   # checksum + title + size
        self.assertEqual(songs["B_Two"]["ib_track_id"], 202)   # checksum + size alone
        self.assertEqual(songs["C"]["ib_track_id"], 203)       # title alone; trashed 205 ignored
        self.assertEqual(counts["paired"], 3)
        self.assertEqual(len({s["ib_track_id"] for s in songs.values()}), 3)

    def test_videos_are_listed_but_never_paired(self):
        shutil.copy(FIXTURE, self.music / "Clip.mp4")
        self.index.scan([self.music])
        library = {"tracks": {"map": {"title": 0, "size": 1, "trashed": 2},
                              "301": ["Clip", (self.music / "Clip.mp4").stat().st_size, False]}}
        counts = self.index.pair(library, {md5(self.music / "Clip.mp4")})
        clip = self.by_name()["Clip"]
        self.assertEqual((clip["kind"], clip["pair_state"]), ("video", "unpaired"))
        self.assertEqual((counts["videos"], counts["songs"], counts["unpaired"]), (1, 3, 3))

    def test_loose_title_match_pairs_only_a_unique_candidate(self):
        self.index.scan([self.music])
        library = {"tracks": {"map": {"title": 0, "size": 1, "trashed": 2},
                              "401": ["One", 1, False],            # never A_One: a prefix means nothing
                              "402": ["a_one ", 2, False],         # A_One, without case or spaces
                              "403": ["b_two", 3, False],          # B_Two has two candidates:
                              "404": ["B_TWO", 4, False]}}         # neither is paired
        self.index.pair(library, set())
        songs = self.by_name()
        self.assertEqual(songs["A_One"]["ib_track_id"], 402)
        self.assertEqual(songs["B_Two"]["pair_state"], "unpaired")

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
        read = []

        def fake_read(path, ffmpeg, bars=magpie_library.WAVE_BARS):
            read.append(Path(path).name)
            return [50] * bars

        saved = magpie_library.read_waveform
        magpie_library.read_waveform = fake_read
        try:
            worker = magpie_library.WaveformWorker(self.index, lambda: "ffmpeg")
            self.assertEqual(worker.pending(), 3)            # the video has none
            self.assertEqual(worker.run_once(), 3)
            self.assertEqual(sorted(read), ["A_One.mp3", "B_Two.mp3", "C.mp3"])
            waves = self.index.waveforms()
            self.assertEqual(len(waves), 3)
            self.assertEqual(waves[self.by_name()["C"]["id"]], ",".join(["50"] * magpie_library.WAVE_BARS))
            self.assertEqual((worker.pending(), worker.run_once()), (0, 0))
            item = self.index.find(self.music / "C.mp3")
            item["md5"] = "changed"
            item.store()
            self.assertNotIn(item.id, self.index.waveforms())
            self.assertEqual(worker.run_once(), 1)
        finally:
            magpie_library.read_waveform = saved

    def test_an_unreadable_file_is_skipped_until_it_changes(self):
        self.index.scan([self.music])

        def broken(path, ffmpeg, bars=magpie_library.WAVE_BARS):
            raise OSError("not audio")

        saved = magpie_library.read_waveform
        magpie_library.read_waveform = broken
        try:
            worker = magpie_library.WaveformWorker(self.index, lambda: "ffmpeg")
            self.assertEqual((worker.run_once(), worker.pending()), (0, 0))
        finally:
            magpie_library.read_waveform = saved

    def test_no_ffmpeg_yet_reads_nothing(self):
        self.index.scan([self.music])
        worker = magpie_library.WaveformWorker(self.index, lambda: None)
        self.assertEqual((worker.run_once(), worker.pending()), (0, 3))


class PeaksTests(unittest.TestCase):

    def test_loudest_of_each_stretch_on_a_0_to_100_scale(self):
        samples = [0, 10, -20, 5, 40, -40, 0, 1]
        self.assertEqual(magpie_library.peaks(samples, 4), [25, 50, 100, 2])

    def test_silence_and_nothing_are_all_zero(self):
        self.assertEqual(magpie_library.peaks([0] * 100, 5), [0] * 5)
        self.assertEqual(magpie_library.peaks([], 3), [0, 0, 0])

    def test_fewer_samples_than_bars(self):
        self.assertEqual(len(magpie_library.peaks([5, -10], 6)), 6)

    @unittest.skipUnless(FFMPEG, "needs an ffmpeg on PATH, or MAGPIE_TEST_BIN")
    def test_real_file_reads_into_the_bar_count(self):
        bars = magpie_library.read_waveform(FIXTURE, FFMPEG)
        self.assertEqual(len(bars), magpie_library.WAVE_BARS)
        self.assertTrue(all(0 <= b <= 100 for b in bars))


@unittest.skipUnless(magpie_library.AVAILABLE, magpie_library.MISSING_REASON)
class LibraryServerTests(ServerTestCase):

    def test_stash_arrives_indexed_and_paired(self):
        server = self.start(upload_log=self.tmp / "uploads.txt")
        self.stash(server, "lib", "Lib_Song")
        status, body = server.call("GET", "/library")
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        song = [s for s in body["songs"] if s["name"] == "Lib_Song"]
        self.assertEqual(len(song), 1)
        self.assertEqual(song[0]["pair_state"], "paired")
        self.assertEqual(song[0]["ib_track_id"], 1)
        self.assertEqual(song[0]["folder"], str(self.tmp / "audio"))

    def test_library_needs_the_token(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/library", auth=False)[0], 401)

    def test_stash_inside_a_library_folder_belongs_to_it(self):
        server = self.start()
        inside = self.tmp / "audio" / "Soundtracks"
        inside.mkdir(parents=True)
        _, job = self.create(server, "sub", "Sub_Song", folder=str(inside))
        self.assertTrue(server.stream("GET", f"/jobs/{job['id']}/events")[-1]["ok"])
        song = [s for s in server.call("GET", "/library")[1]["songs"] if s["name"] == "Sub_Song"][0]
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
        server = self.start(upload_log=self.tmp / "uploads.txt")
        self.stash(server, "mv", "Mv_Song")
        song = [s for s in server.call("GET", "/library")[1]["songs"] if s["name"] == "Mv_Song"][0]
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


class FakeIBroadcast:
    """iBroadcast for the editor tests: a library held in memory, and every
    write request recorded."""

    def __init__(self):
        import magpie_ibroadcast
        self.IBroadcastError = magpie_ibroadcast.IBroadcastError
        self.decode_table = magpie_ibroadcast.decode_table
        self.tracks, self.albums, self.artists, self.md5s, self.calls = {}, {}, {}, set(), []
        self.fail_delete = False

    def album(self, name):
        for aid, row in self.albums.items():
            if row["name"] == name:
                return aid
        aid = 900 + len(self.albums)
        self.albums[aid] = {"name": name, "trashed": False}
        return aid

    def artist(self, name):
        for aid, row in self.artists.items():
            if row["name"] == name:
                return aid
        aid = 800 + len(self.artists)
        self.artists[aid] = {"name": name, "trashed": False}
        return aid

    def track(self, tid, title, album, size, track=0, plays=3, artist=None):
        self.tracks[tid] = {"title": title, "album_id": self.album(album) if album else 0,
                            "artist_id": self.artist(artist) if artist else 0,
                            "size": size, "track": track, "plays": plays, "trashed": False}

    def usable_token(self, log=None):
        return {"access_token": "fake"}

    def not_connected(self):
        return self.IBroadcastError("Magpie isn't connected to iBroadcast.", "connect_ibroadcast")

    def fetch_library(self, token):
        def table(rows, fields):
            out = {"map": {f: i for i, f in enumerate(fields)}}
            out.update({str(k): [v[f] for f in fields] for k, v in rows.items()})
            return out
        return {"tracks": table(self.tracks, ("title", "album_id", "artist_id", "size", "track", "plays", "trashed")),
                "albums": table(self.albums, ("name", "trashed")),
                "artists": table(self.artists, ("name", "trashed"))}

    def library_md5s(self, token):
        return set(self.md5s)

    def update_tracks(self, rows, token):
        self.calls.append(("update_track", rows))
        for row in rows:
            track = self.tracks[row["file_id"]]
            if "title" in row:
                track["title"] = row["title"]
            if "album_id" in row:      # as in iBroadcast: a name alone is ignored
                track["album_id"] = row["album_id"]
            if "artist_id" in row:      # as in iBroadcast: a name alone is ignored
                track["artist_id"] = row["artist_id"]

    def create_artist(self, name, token):
        self.calls.append(("create_artist", name))
        aid = 800 + len(self.artists)
        self.artists[aid] = {"name": name, "trashed": False}
        return aid

    def create_album(self, name, artist_id, token):
        self.calls.append(("create_album", name))
        aid = 900 + len(self.albums)
        self.albums[aid] = {"name": name, "trashed": False}
        return aid

    def delete_tracks(self, ids, token):
        self.calls.append(("delete", list(ids)))
        if self.fail_delete:
            raise self.IBroadcastError("iBroadcast server error (HTTP 500). Try again later.")
        for tid in ids:
            self.tracks.pop(int(tid), None)

    def library_lastmodified(self, token):
        return str(len(self.calls))

    def download_track(self, tid, file_path, dest, token):
        self.calls.append(("download", tid))
        shutil.copy(FIXTURE, dest)
        return dest


class FakeTags:
    """magpie_tags with tags written by mediafile instead of ffmpeg."""

    @staticmethod
    def set_tags(path, tags, ffmpeg):
        from mediafile import MediaFile
        tagged = MediaFile(str(path))
        for key, value in tags.items():
            setattr(tagged, key, value or None)
        tagged.save()
        return True


ALBUM_TITLE = [{"field": "album"}, {"text": "_"}, {"field": "title"}]


@unittest.skipUnless(magpie_library.AVAILABLE, magpie_library.MISSING_REASON)
class EditorTests(unittest.TestCase):

    def setUp(self):
        import send2trash
        import magpie_server
        self.tmp = Path(tempfile.mkdtemp(prefix="magpie-editor-"))
        os.environ["BEETSDIR"] = str(self.tmp / "beets")
        self.music, self.trash = self.tmp / "music", self.tmp / "Trash"
        self.music.mkdir()
        self.trash.mkdir()
        # Never the user's real Trash.
        self.saved_trash = send2trash.send2trash
        send2trash.send2trash = lambda path: shutil.move(path, self.trash / Path(path).name)
        self.ib = FakeIBroadcast()
        self.index = magpie_library.SongIndex(self.tmp / "db" / "library.db")
        self.rule = [{"field": "title"}]
        self.editor = magpie_library.LibraryEditor(
            self.index, self.ib, FakeTags, ffmpeg=lambda: "ffmpeg",
            name_for=lambda record: magpie_server.file_name(self.rule, record),
            audio_dir=lambda: self.music)

    def tearDown(self):
        import send2trash
        send2trash.send2trash = self.saved_trash
        shutil.rmtree(self.tmp, ignore_errors=True)

    def song_file(self, stem, title=None, album=None):
        from mediafile import MediaFile
        path = self.music / f"{stem}.mp3"
        shutil.copy(FIXTURE, path)
        tagged = MediaFile(str(path))
        tagged.title, tagged.album = title or stem, album
        tagged.save()
        return path

    def paired(self, path, tid):
        self.index.scan([self.music])
        item = [i for i in self.index._items() if i.filepath == path][0]
        item["ib_track_id"], item["pair_state"] = tid, "paired"
        item.store()
        return item

    def tags(self, path):
        from mediafile import MediaFile
        tagged = MediaFile(str(path))
        return tagged.title, tagged.album

    def test_edit_writes_the_file_names_it_by_the_rule_and_edits_the_track_in_place(self):
        path = self.song_file("Rude", album="Heart2Hearts")
        self.ib.track(201, "Rude", "Heart2Hearts", path.stat().st_size, plays=7)
        self.ib.album("Hearts2Hearts")
        item = self.paired(path, 201)
        self.rule[:] = ALBUM_TITLE
        result = self.editor.edit(item.id, "Rude", "", "Hearts2Hearts")
        new = self.music / "Hearts2Hearts_Rude.mp3"
        self.assertFalse(path.exists())
        self.assertEqual(self.tags(new), ("Rude", "Hearts2Hearts"))
        self.assertEqual(result["previous"], {"title": "Rude", "artist": "", "album": "Heart2Hearts"})
        self.assertEqual(self.ib.calls, [("update_track", [{
            "file_id": 201, "album_id": self.ib.album("Hearts2Hearts"), "album": "Hearts2Hearts"}])])
        track = self.ib.tracks[201]
        self.assertEqual((track["title"], track["plays"]), ("Rude", 7))
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "synced")
        # Undo is an edit back to the previous details.
        self.editor.edit(item.id, **result["previous"])
        self.assertEqual(self.tags(self.music / "Heart2Hearts_Rude.mp3"), ("Rude", "Heart2Hearts"))
        self.assertEqual(self.ib.albums[self.ib.tracks[201]["album_id"]]["name"], "Heart2Hearts")

    def test_an_edit_onto_an_existing_name_changes_nothing(self):
        a = self.song_file("Alpha")
        self.song_file("Beta")
        item = self.paired(a, 301)
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.edit(item.id, "Beta", "", "")
        self.assertEqual(caught.exception.action, "edit_again")
        self.assertTrue(a.exists())
        self.assertEqual(self.tags(a), ("Alpha", None))
        self.assertEqual(self.ib.calls, [])

    def test_a_song_needs_a_title(self):
        item = self.paired(self.song_file("Named"), 302)
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.edit(item.id, "  ", "Someone", "")
        self.assertEqual(caught.exception.action, "edit_again")
        self.assertTrue((self.music / "Named.mp3").exists())

    def test_move_keeps_the_song_its_details_and_its_track(self):
        path = self.song_file("Dune_WormRide", album="Dune")
        self.ib.track(501, "Dune_WormRide", "Dune", path.stat().st_size)
        item = self.paired(path, 501)
        before = md5(path)
        sub = self.music / "Soundtracks"
        sub.mkdir()
        result = self.editor.move(item.id, sub, self.music)
        moved = sub / "Dune_WormRide.mp3"
        self.assertFalse(path.exists())
        self.assertEqual(md5(moved), before)
        self.assertEqual(result["previous_folder"], str(self.music))
        song = self.index.song(self.index.get(item.id))
        self.assertEqual((song["path"], song["folder"], song["ib_track_id"]), (str(moved), str(self.music), 501))
        self.assertEqual(self.ib.calls, [])               # iBroadcast has nothing to change
        self.assertEqual(self.index.scan([self.music])["songs"], 1)
        self.editor.move(item.id, self.music, self.music)  # undo is a move back
        self.assertTrue(path.exists())

    def test_move_onto_an_existing_name_changes_nothing(self):
        path = self.song_file("Same_Name")
        other = self.tmp / "other"
        other.mkdir()
        shutil.copy(FIXTURE, other / "Same_Name.mp3")
        item = self.paired(path, 502)
        with self.assertRaises(magpie_library.EditError) as caught:
            self.editor.move(item.id, other, other)
        self.assertEqual(caught.exception.action, "none")
        self.assertTrue(path.exists())
        self.assertEqual(self.index.song(self.index.get(item.id))["path"], str(path))

    def test_delete_trashes_the_file_and_the_track(self):
        path = self.song_file("AC3_Farewell", album="AC")
        self.ib.track(401, "AC3_Farewell", "AC", path.stat().st_size)
        item = self.paired(path, 401)
        result = self.editor.delete([item.id])
        self.assertEqual(result, {item.id: {"deleted": True}})
        self.assertFalse(path.exists())
        self.assertTrue((self.trash / "AC3_Farewell.mp3").exists())
        self.assertNotIn(401, self.ib.tracks)
        self.assertIsNone(self.index.get(item.id))

    def test_delete_with_ibroadcast_left_alone_keeps_the_track(self):
        path = self.song_file("Keep_Online", album="Keep")
        self.ib.track(403, "Keep_Online", "Keep", path.stat().st_size)
        item = self.paired(path, 403)
        self.editor.delete_remote = lambda: False
        self.assertEqual(self.editor.delete([item.id]), {item.id: {"deleted": True}})
        self.assertTrue((self.trash / "Keep_Online.mp3").exists())
        self.assertIn(403, self.ib.tracks)
        self.assertNotIn(("delete", [403]), self.ib.calls)
        only = self.editor.sync_view()["groups"]["only_in_ibroadcast"]
        self.assertEqual([e["ib_track_id"] for e in only], [403])

    def test_delete_whose_ibroadcast_half_fails_stays_listed_and_retries(self):
        path = self.song_file("Keep_Trying")
        self.ib.track(402, "Keep_Trying", "Keep", path.stat().st_size)
        item = self.paired(path, 402)
        self.ib.fail_delete = True
        result = self.editor.delete([item.id])
        self.assertFalse(result[item.id]["deleted"])
        song = self.index.song(self.index.get(item.id))
        self.assertEqual(song["ib_state"], "failed")
        self.assertTrue((self.trash / "Keep_Trying.mp3").exists())   # can be put back
        self.ib.fail_delete = False
        self.assertTrue(self.editor.delete([item.id])[item.id]["deleted"])
        self.assertNotIn(402, self.ib.tracks)

    def test_download_names_by_the_rule_and_tags_from_ibroadcast(self):
        from mediafile import MediaFile
        self.ib.track(701, "Song", "Remote", 5555, track=4, artist="Someone")
        self.rule[:] = ALBUM_TITLE
        result = self.editor.apply("download", [701])
        self.assertEqual(result, {701: {"ok": True}})
        path = self.music / "Remote_Song.mp3"
        self.assertTrue(path.is_file())
        tagged = MediaFile(str(path))
        self.assertEqual((tagged.title, tagged.artist, tagged.album, tagged.track), ("Song", "Someone", "Remote", 4))
        song = self.index.song(self.index.find(path))
        self.assertEqual((song["ib_track_id"], song["pair_state"], song["ib_state"]), (701, "paired", "synced"))
        self.assertEqual(self.editor.sync_view()["counts"]["only_in_ibroadcast"], 0)
        again = self.editor.apply("download", [701])[701]
        self.assertFalse(again["ok"])
        self.assertEqual(self.ib.calls.count(("download", 701)), 1)

    def test_artist_is_written_to_the_file_and_moved_in_ibroadcast(self):
        path = self.song_file("Jazz_Blue")
        self.ib.track(801, "Jazz_Blue", "Jazz", path.stat().st_size, artist="Someone", plays=5)
        self.ib.artist("Miles Davis")
        item = self.paired(path, 801)
        result = self.editor.edit(item.id, "Jazz_Blue", "Miles Davis", "")
        from mediafile import MediaFile
        self.assertEqual(MediaFile(str(path)).artist, "Miles Davis")
        self.assertEqual(result["previous"]["artist"], "")
        self.assertEqual(result["song"]["artist"], "Miles Davis")
        self.assertEqual(result["song"]["ib_state"], "synced")
        track = self.ib.tracks[801]
        self.assertEqual((self.ib.artists[track["artist_id"]]["name"], track["plays"]), ("Miles Davis", 5))
        self.assertEqual(self.ib.albums[track["album_id"]]["name"], "Jazz")   # an empty album leaves iBroadcast's

    def test_new_artist_is_created_in_ibroadcast(self):
        path = self.song_file("Jazz_Green")
        self.ib.track(802, "Jazz_Green", "Jazz", path.stat().st_size, artist="Someone", plays=4)
        item = self.paired(path, 802)
        song = self.editor.edit(item.id, "Jazz_Green", "Nobody Yet", "")["song"]
        self.assertEqual((song["artist"], song["ib_state"]), ("Nobody Yet", "synced"))
        self.assertEqual(self.ib.calls[0], ("create_artist", "Nobody Yet"))
        track = self.ib.tracks[802]
        self.assertEqual((self.ib.artists[track["artist_id"]]["name"], track["plays"]), ("Nobody Yet", 4))

    def test_new_album_is_created_in_ibroadcast(self):
        path = self.song_file("Song", album="Old")
        self.ib.track(803, "Song", "Old", path.stat().st_size, plays=6)
        item = self.paired(path, 803)
        self.editor.edit(item.id, "Song", "", "Brand New")
        self.assertIn(("create_album", "Brand New"), self.ib.calls)
        track = self.ib.tracks[803]
        self.assertEqual((track["title"], self.ib.albums[track["album_id"]]["name"], track["plays"]),
                         ("Song", "Brand New", 6))
        self.assertEqual(self.tags(path), ("Song", "Brand New"))
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "synced")

    def test_editing_a_song_not_in_ibroadcast_backs_it_up(self):
        path = self.song_file("Local_Only")
        self.index.scan([self.music])
        item = self.index.find(path)
        started = []
        self.editor._upload_ids = lambda ids: started.append(ids)
        song = self.editor.edit(item.id, "Local_Only", "Me", "")["song"]
        self.assertEqual(song["ib_state"], "uploading")
        for _ in range(50):
            if started:
                break
            import time; time.sleep(0.02)
        self.assertEqual(started, [[item.id]])

    def test_editing_a_video_renames_it_and_leaves_its_contents_alone(self):
        clip = self.music / "Clip.mp4"
        shutil.copy(FIXTURE, clip)
        before = md5(clip)
        self.index.scan([self.music])
        item = self.index.find(clip)
        saved = FakeTags.set_tags
        FakeTags.set_tags = staticmethod(lambda *a: self.fail("a video must not be retagged"))
        try:
            song = self.editor.edit(item.id, "Clip Renamed", "", "")["song"]
        finally:
            FakeTags.set_tags = saved
        self.assertEqual(md5(self.music / "Clip Renamed.mp4"), before)
        self.assertEqual((song["name"], song["title"]), ("Clip Renamed", "Clip Renamed"))
        self.assertNotIn("Clip Renamed", [e["name"] for e in self.editor.sync_view()["groups"]["not_in_ibroadcast"]])

    def test_sync_view_compares_the_files_details_with_ibroadcast(self):
        same = self.song_file("Dune_WormRide", album="Dune")
        own_album = self.song_file("Mix_Song", album="Real Album")     # the name says nothing about the album
        remote_rename = self.song_file("Bond_Old", album="Bond")
        local_change = self.song_file("AC4_Chase", album="AC")
        unpaired = self.song_file("Espresso")
        numbered = self.song_file("DX_Theme", album="DX")
        self.ib.track(1, "Dune_WormRide", "Dune", same.stat().st_size)
        self.ib.track(2, "Mix_Song", "Real Album", own_album.stat().st_size)
        self.ib.track(3, "Bond_New", "Bond", remote_rename.stat().st_size)
        self.ib.track(4, "AC4_Chase", "AC4", local_change.stat().st_size)
        self.ib.track(5, "DX_Theme", "DX", numbered.stat().st_size, track=12)   # track numbers aren't compared
        self.ib.track(6, "Only_Online", "Elsewhere", 1234)
        self.ib.md5s = {md5(remote_rename)}      # its bytes are exactly as uploaded
        for path, tid in ((same, 1), (own_album, 2), (remote_rename, 3), (local_change, 4), (numbered, 5)):
            self.paired(path, tid)
        self.index.scan([self.music])

        view = self.editor.sync_view()
        self.assertEqual(sorted(view["groups"]), ["changed_on_mac", "missing", "not_in_ibroadcast",
                                                  "only_in_ibroadcast", "renamed_in_ibroadcast"])
        names = {group: [e["name"] if "name" in e else e["remote"]["title"] for e in entries]
                 for group, entries in view["groups"].items()}
        self.assertEqual(names["renamed_in_ibroadcast"], ["Bond_Old"])
        self.assertEqual(names["changed_on_mac"], ["AC4_Chase"])
        self.assertEqual(names["not_in_ibroadcast"], ["Espresso"])
        self.assertEqual(names["only_in_ibroadcast"], ["Only_Online"])
        self.assertEqual((view["counts"]["matching"], view["counts"]["to_review"]), (3, 4))

        ids = {e["name"]: e["id"] for g in view["groups"].values() for e in g if "id" in e}
        self.editor.apply("use_ibroadcast", [ids["Bond_Old"]])
        self.editor.apply("send", [ids["AC4_Chase"]])
        self.assertEqual(self.tags(self.music / "Bond_New.mp3"), ("Bond_New", "Bond"))
        self.assertEqual(self.ib.albums[self.ib.tracks[4]["album_id"]]["name"], "AC")
        after = self.editor.sync_view()["counts"]
        self.assertEqual((after["renamed_in_ibroadcast"], after["changed_on_mac"], after["matching"]), (0, 0, 5))


if __name__ == "__main__":
    unittest.main()
