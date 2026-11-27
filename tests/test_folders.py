#!/usr/bin/env python3
"""Library folders: the list, the two defaults, and a stash that picks its folder.

Each test runs the real server (tests/serve_fake.py) with all state in a
temporary MAGPIE_HOME, so the user's own config.json is never read or written.
"""

import json
import shutil
import unittest
from pathlib import Path

from test_jobs import ServerTestCase


class FolderTests(ServerTestCase):

    def folders(self, server):
        status, body = server.call("GET", "/folders")
        self.assertEqual(status, 200)
        return body["folders"]

    def paths(self, server):
        return [f["path"] for f in self.folders(server)]

    def test_list_starts_with_the_two_defaults(self):
        server = self.start()
        folders = self.folders(server)
        self.assertEqual([f["path"] for f in folders],
                         [str(self.tmp / "audio"), str(self.tmp / "video")])
        self.assertEqual([(f["audio_default"], f["video_default"]) for f in folders],
                         [(True, False), (False, True)])
        saved = json.loads((self.tmp / "config.json").read_text())
        self.assertEqual(saved["library_folders"], [str(self.tmp / "audio"), str(self.tmp / "video")])

    def test_playlist_subfolder_adds_its_parent_once(self):
        """A stash saved into <folder>/<playlist> puts <folder> on the list,
        once, when the list is first filled from the job history."""
        config_path = self.tmp / "config.json"
        config = json.loads(config_path.read_text()) if config_path.exists() else {}
        first = self.start()
        other = self.tmp / "other"
        other.mkdir()
        self.assertEqual(first.call("POST", "/folders", {"path": str(other)})[0], 200)
        for name in ("Mix", "Mix2"):
            _, job = first.call("POST", "/jobs", {
                "url": "https://www.youtube.com/playlist?list=PL" + name, "name": name,
                "format": "mp3", "playlist": True, "folder": str(other)})
            done = first.stream("GET", f"/jobs/{job['id']}/events")[-1]
            self.assertTrue(done["ok"], done)
        first.kill()

        config = json.loads(config_path.read_text())
        del config["library_folders"]           # as if this server version were new
        config_path.write_text(json.dumps(config))
        second = self.start()
        self.assertEqual(self.paths(second),
                         [str(self.tmp / "audio"), str(self.tmp / "video"), str(other)])

    def test_missing_folder_stays_listed(self):
        server = self.start()
        extra = self.tmp / "extra"
        extra.mkdir()
        server.call("POST", "/folders", {"path": str(extra)})
        extra.rename(self.tmp / "extra-renamed")
        entry = [f for f in self.folders(server) if f["path"] == str(extra)]
        self.assertEqual(len(entry), 1)
        self.assertFalse(entry[0]["exists"])

    def test_default_must_be_on_the_list(self):
        server = self.start()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        status, body = server.call("POST", "/folders/default", {"kind": "audio", "path": str(elsewhere)})
        self.assertEqual(status, 400)
        self.assertEqual((body["error"], body["action"]), ("That folder isn't in Magpie's list anymore.", "refresh"))
        server.call("POST", "/folders", {"path": str(elsewhere)})
        status, body = server.call("POST", "/folders/default", {"kind": "audio", "path": str(elsewhere)})
        self.assertEqual(status, 200)
        audio = [f["path"] for f in body["folders"] if f["audio_default"]]
        self.assertEqual(audio, [str(elsewhere)])
        self.assertIn(str(self.tmp / "audio"), [f["path"] for f in body["folders"]])

    def test_remove_keeps_files_and_refuses_a_default(self):
        server = self.start()
        extra = self.tmp / "extra"
        extra.mkdir()
        (extra / "keep.mp3").write_bytes(b"x")
        server.call("POST", "/folders", {"path": str(extra)})
        status, _ = server.call("POST", "/folders/remove", {"path": str(extra)})
        self.assertEqual(status, 200)
        self.assertNotIn(str(extra), self.paths(server))
        self.assertTrue((extra / "keep.mp3").exists())
        status, body = server.call("POST", "/folders/remove", {"path": str(self.tmp / "audio")})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "Audio downloads go to “audio”. Choose another folder for audio downloads first.")

    def test_stash_to_an_unlisted_folder_is_refused(self):
        server = self.start()
        stray = self.tmp / "stray"
        status, body = self.create(server, "nope", "Nope", folder=str(stray))
        self.assertEqual(status, 400)
        self.assertEqual(body["action"], "pick_folder")
        self.assertFalse(stray.exists())
        self.assertEqual(self.files("Nope"), [])

    def test_mp3_stash_into_the_video_folder(self):
        server = self.start()
        video = self.tmp / "video"
        _, job = self.create(server, "tovideo", "ToVideo", folder=str(video))
        self.assertEqual(job["folder"], str(video))
        done = server.stream("GET", f"/jobs/{job['id']}/events")[-1]
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["path"], str(video / "ToVideo.mp3"))
        self.assertTrue((video / "ToVideo.mp3").is_file())
        self.assertEqual(self.files("ToVideo"), [])

    def test_folder_endpoints_need_the_token(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/folders", auth=False)[0], 401)
        self.assertEqual(server.call("POST", "/folders", {"path": "/tmp"}, auth=False)[0], 401)


if __name__ == "__main__":
    unittest.main()
