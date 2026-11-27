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
from test_jobs import ServerTestCase  # noqa: E402

FIXTURE = HERE / "fixtures" / "silence.mp3"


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

    def test_edit_endpoints_refuse_bad_requests(self):
        server = self.start()
        status, body = server.call("POST", "/library/rename", {"id": 99999, "name": "X"})
        self.assertEqual(status, 400)
        self.assertEqual((body["error"], body["action"]), ("That song is no longer in the list.", "refresh"))
        self.assertEqual(server.call("POST", "/library/delete", {"ids": []})[0], 400)
        self.assertEqual(server.call("GET", "/library/sync")[0], 502)   # no iBroadcast login


class FakeIBroadcast:
    """iBroadcast for the editor tests: a library held in memory, and every
    write request recorded. update_track, trash and empty_trash behave as the
    web editor's requests do."""

    IBroadcastError = magpie_library_ib = None

    def __init__(self):
        import magpie_ibroadcast
        self.IBroadcastError = magpie_ibroadcast.IBroadcastError
        self.decode_table = magpie_ibroadcast.decode_table
        self.tracks, self.albums, self.md5s, self.calls = {}, {}, set(), []
        self.fail_delete = False

    def album(self, name):
        for aid, row in self.albums.items():
            if row["name"] == name:
                return aid
        aid = 900 + len(self.albums)
        self.albums[aid] = {"name": name, "trashed": False}
        return aid

    def track(self, tid, title, album, size, track=0, plays=3):
        self.tracks[tid] = {"title": title, "album_id": self.album(album) if album else 0,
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
        return {"tracks": table(self.tracks, ("title", "album_id", "size", "track", "plays", "trashed")),
                "albums": table(self.albums, ("name", "trashed"))}

    def library_md5s(self, token):
        return set(self.md5s)

    def update_tracks(self, rows, token):
        self.calls.append(("update_track", rows))
        for row in rows:
            track = self.tracks[row["file_id"]]
            if "title" in row:
                track["title"] = row["title"]
            if "album_id" in row:
                track["album_id"] = row["album_id"]
            elif "album" in row:
                track["album_id"] = self.album(row["album"])

    def delete_tracks(self, ids, token):
        self.calls.append(("delete", list(ids)))
        if self.fail_delete:
            raise self.IBroadcastError("iBroadcast server error (HTTP 500). Try again later.")
        for tid in ids:
            self.tracks.pop(int(tid), None)

    def library_lastmodified(self, token):
        return str(len(self.calls))


class FakeTags:
    """magpie_tags with tags written by mediafile instead of ffmpeg."""

    import magpie_tags as _real
    parse_name = staticmethod(_real.parse_name)

    @staticmethod
    def set_tags(path, tags, ffmpeg):
        from mediafile import MediaFile
        tagged = MediaFile(str(path))
        for key, value in tags.items():
            setattr(tagged, key, value or None)
        tagged.save()
        return True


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
        aliases = {"AC": "AC", "AC4": "AC"}
        self.editor = magpie_library.LibraryEditor(
            self.index, self.ib, FakeTags, lambda: (magpie_server.sanitize, aliases, "ffmpeg"))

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

    def test_rename_moves_the_file_retags_it_and_edits_the_track_in_place(self):
        path = self.song_file("Heart2Hearts_Rude", album="Heart2Hearts")
        self.ib.track(201, "Heart2Hearts_Rude", "Heart2Hearts", path.stat().st_size, plays=7)
        self.ib.album("Hearts2Hearts")
        item = self.paired(path, 201)
        result = self.editor.rename(item.id, "Hearts2Hearts_Rude")
        new = self.music / "Hearts2Hearts_Rude.mp3"
        self.assertFalse(path.exists())
        self.assertEqual(self.tags(new), ("Hearts2Hearts_Rude", "Hearts2Hearts"))
        self.assertEqual(result["previous_name"], "Heart2Hearts_Rude")
        self.assertEqual(self.ib.calls, [("update_track", [{
            "file_id": 201, "title": "Hearts2Hearts_Rude",
            "album_id": self.ib.album("Hearts2Hearts"), "album": "Hearts2Hearts"}])])
        track = self.ib.tracks[201]
        self.assertEqual((track["title"], track["plays"]), ("Hearts2Hearts_Rude", 7))
        self.assertEqual(self.index.song(self.index.get(item.id))["ib_state"], "synced")
        # Undo is a rename back.
        self.editor.rename(item.id, result["previous_name"])
        self.assertTrue(path.exists())
        self.assertEqual(self.ib.tracks[201]["title"], "Heart2Hearts_Rude")

    def test_rename_onto_an_existing_name_changes_nothing(self):
        a = self.song_file("Alpha")
        self.song_file("Beta")
        item = self.paired(a, 301)
        with self.assertRaises(magpie_library.EditError):
            self.editor.rename(item.id, "Beta")
        self.assertTrue(a.exists())
        self.assertEqual(self.ib.calls, [])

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

    def test_sync_view_groups_and_actions(self):
        same = self.song_file("Dune_WormRide", album="Dune")
        stale = self.song_file("Equalizer_Destroying", title="Equalizer2_Destroying", album="Equalizer2")
        remote_rename = self.song_file("Bond_Old", album="Bond")
        local_change = self.song_file("AC4_Chase", title="AC4_Chase", album="AC")
        unpaired = self.song_file("Espresso")
        numbers = self.song_file("DX_Theme", album="DX")
        self.ib.track(1, "Dune_WormRide", "Dune", same.stat().st_size)
        self.ib.track(2, "Equalizer_Destroying", "Equalizer", stale.stat().st_size)
        self.ib.track(3, "Bond_New", "Bond", remote_rename.stat().st_size)
        self.ib.track(4, "AC4_Chase", "AC4", local_change.stat().st_size)
        self.ib.track(5, "DX_Theme", "DX", numbers.stat().st_size, track=12)
        self.ib.track(6, "Only_Online", "Elsewhere", 1234)
        self.ib.md5s = {md5(remote_rename)}      # its bytes are exactly as uploaded
        for path, tid in ((same, 1), (stale, 2), (remote_rename, 3), (local_change, 4), (numbers, 5)):
            self.paired(path, tid)
        self.index.scan([self.music])

        view = self.editor.sync_view()
        names = {group: [e["name"] if "name" in e else e["remote"]["title"] for e in entries]
                 for group, entries in view["groups"].items()}
        self.assertEqual(names["tags_out_of_date"], ["Equalizer_Destroying"])
        self.assertEqual(names["renamed_in_ibroadcast"], ["Bond_Old"])
        self.assertEqual(names["changed_on_mac"], ["AC4_Chase"])
        self.assertEqual(names["not_in_ibroadcast"], ["Espresso"])
        self.assertEqual(names["only_in_ibroadcast"], ["Only_Online"])
        self.assertEqual((view["counts"]["matching"], view["counts"]["track_numbers_only"]), (2, 1))

        ids = {e["name"]: e["id"] for g in view["groups"].values() for e in g if "id" in e}
        self.editor.apply("fix_tags", [ids["Equalizer_Destroying"]])
        self.editor.apply("use_ibroadcast_name", [ids["Bond_Old"]])
        self.editor.apply("send", [ids["AC4_Chase"]])
        self.assertEqual(self.tags(self.music / "Equalizer_Destroying.mp3"), ("Equalizer_Destroying", "Equalizer"))
        self.assertTrue((self.music / "Bond_New.mp3").exists())
        self.assertEqual(self.ib.albums[self.ib.tracks[4]["album_id"]]["name"], "AC")
        after = self.editor.sync_view()["counts"]
        self.assertEqual((after["tags_out_of_date"], after["renamed_in_ibroadcast"], after["changed_on_mac"]), (0, 0, 0))
        self.assertEqual(after["matching"], 5)
        numbered = self.editor.sync_view(include_track_numbers=True)["groups"]["track_numbers"]
        self.assertEqual([(e["name"], e["local_track"], e["remote_track"]) for e in numbered], [("DX_Theme", 0, 12)])


if __name__ == "__main__":
    unittest.main()
