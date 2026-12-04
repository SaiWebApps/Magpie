#!/usr/bin/env python3
"""Run the real Magpie server for a test, isolated from the live one.

MAGPIE_HOME (set by the test) puts every config, state and log file into a
temporary folder, and MAGPIE_TEST_PORT picks the port, so a test never
touches the user's files or the server on port 7865. yt-dlp, ffmpeg, ffprobe
and deno are the app's own bundled copies, the ones `make check` installs.

A test that backs up to iBroadcast puts a copy of the app's login in that
folder (tests/test_jobs.py). MAGPIE_TEST_CONFIRM_TIMEOUT shortens how long
the server waits for iBroadcast to list an upload.
"""

import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import magpie_ibroadcast  # noqa: E402
import magpie_paths  # noqa: E402
import magpie_server  # noqa: E402

magpie_server.LISTEN_PORT = int(os.environ["MAGPIE_TEST_PORT"])
magpie_paths.DIRS.bin = magpie_paths.Dirs(env={k: v for k, v in os.environ.items() if k != "MAGPIE_HOME"}).bin

# Renewing a login can replace the one iBroadcast accepts. A copy renewed here
# would leave the app's own login unusable, so a test server never renews;
# the test run hands it a login with time to spare instead.


def never_renew(token):
    raise magpie_ibroadcast.IBroadcastError(magpie_ibroadcast.EXPIRED, "connect_ibroadcast",
                                            "a test server never renews its copy of the login")


magpie_ibroadcast.refresh_token = never_renew
if os.environ.get("MAGPIE_TEST_CONFIRM_TIMEOUT"):
    magpie_ibroadcast.CONFIRM_TIMEOUT = float(os.environ["MAGPIE_TEST_CONFIRM_TIMEOUT"])

# Never the user's real Trash: a Trash folder inside MAGPIE_HOME.
try:
    import send2trash

    def fake_send2trash(path):
        trash = Path(os.environ["MAGPIE_HOME"]) / "Trash"
        trash.mkdir(exist_ok=True)
        shutil.move(str(path), str(trash / Path(path).name))

    send2trash.send2trash = fake_send2trash
except ImportError:
    pass

magpie_server.main()
