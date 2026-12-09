"""Live YouTube userscript functional tests.

Opens real YouTube watch and playlist pages in headless Chromium with the
shipped stash_form.js and magpie.user.js, clicks the injected Stash / Stash
Playlist buttons, and verifies the resulting files, library entries, and
post-reload saved status against an isolated test Magpie server.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from test_jobs import RUN, ZOO, ServerTestCase, length, video_id

HERE = Path(__file__).resolve().parent
DRIVER = HERE / "youtube_userscript_driver.mjs"
TINY_PLAYLIST = f"https://www.youtube.com/watch?v={video_id(ZOO)}&list=UU4QobU6STFB0P71PMvOGN5A"


def _node():
    for candidate in (shutil.which("node"), "/opt/homebrew/bin/node", "/usr/local/bin/node"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise AssertionError("node is required for live YouTube userscript tests")


class YouTubeUserscriptTests(ServerTestCase):

    def _run_driver(self, mode, url, server, title=None):
        cmd = [_node(), str(DRIVER), "--mode", mode, "--url", url, "--server", f"http://127.0.0.1:{server.port}"]
        if title:
            cmd.extend(["--title", title])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240, env=dict(os.environ))
        self.assertEqual(proc.returncode, 0, f"YouTube userscript driver failed ({mode}):\n{proc.stderr}\n{proc.stdout}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_watch_page_stash_edit_and_reload_status(self):
        server = self.start()
        custom_title = f"{RUN}_YouTubeClick"
        result = self._run_driver("watch", ZOO, server, title=custom_title)
        self.assertTrue(result["ok"])
        self.assertIn("✓", result["statusText"])
        self.assertIn("✓", result["reloadStatus"])

        saved = self.tmp / "audio" / f"{custom_title}.mp3"
        self.assertTrue(saved.is_file(), f"expected {saved} on disk; audio dir has {list((self.tmp / 'audio').iterdir())}")
        self.assertAlmostEqual(length(saved), 19, delta=3)

        _, library = server.call("GET", "/library")
        names = [s["name"] for s in library["songs"]]
        self.assertIn(custom_title, names)

    def test_playlist_page_stash_playlist_button(self):
        server = self.start()
        result = self._run_driver("playlist", TINY_PLAYLIST, server)
        self.assertTrue(result["ok"])
        self.assertIn("✓", result["statusText"])

        audio_files = list((self.tmp / "audio").rglob("*.mp3"))
        self.assertEqual(len(audio_files), 1, f"expected 1 playlist mp3, found {audio_files}")
        self.assertAlmostEqual(length(audio_files[0]), 19, delta=3)

        _, library = server.call("GET", "/library")
        self.assertEqual(len(library["songs"]), 1)


if __name__ == "__main__":
    unittest.main()
