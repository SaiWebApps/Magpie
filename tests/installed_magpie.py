"""The Magpie installed on this Mac, as the app window and YouTube button tests
reach it: its own server (on the port the app uses), its folders and settings,
and its process. Nothing here is set for this machine; it's all read from the
app.

Every song these tests make is named after RUN. forget() removes each one the
way a person would (Magpie's own delete), then takes away what that leaves:
the copy kept for Undo, the lines in the activity list and the job list, and
any iBroadcast track left with that title.
"""

import http.client
import json
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import magpie_paths
import magpie_server
from test_jobs import RUN, ib_delete, ib_tracks  # noqa: F401  (re-exported for the UI tests)

HERE = Path(__file__).resolve().parent
APP_DIRS = magpie_paths.Dirs(env={})
PORT = magpie_server.LISTEN_PORT
STAMP = RUN.split("_", 1)[1].replace("_", " ")      # names with no "_", so each shows as one line of text


def bundle_id():
    return json.loads((HERE.parent / "desktop" / "src-tauri" / "tauri.conf.json").read_text())["identifier"]


def running_app():
    """The installed Magpie's process, opened first if it isn't running."""
    from AppKit import NSRunningApplication, NSWorkspace
    ident = bundle_id()
    found = NSRunningApplication.runningApplicationsWithBundleIdentifier_(ident)
    if not found:
        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(ident)
        if url is None:
            raise AssertionError("Magpie isn't installed: make install")
        subprocess.run(["open", "-g", url.path()], check=True)
        deadline = time.time() + 30
        while not found and time.time() < deadline:
            time.sleep(0.5)
            found = NSRunningApplication.runningApplicationsWithBundleIdentifier_(ident)
    if not found:
        raise AssertionError("Magpie didn't open")
    return found[0]


class Server:
    """The server the app itself runs and talks to."""

    def __init__(self):
        self.token = None

    def call(self, method, path, body=None, timeout=120):
        for _ in range(2):
            if self.token is None:
                self.token = self._send("GET", "/token", None, timeout)[1]["token"]
            status, data = self._send(method, path, body, timeout)
            if status != 401:
                return status, data
            self.token = None
        return status, data

    def _send(self, method, path, body, timeout):
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        conn.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, (json.loads(raw) if raw else None)

    def get(self, path):
        status, data = self.call("GET", path)
        if status != 200:
            raise AssertionError(f"GET {path}: {status} {data}")
        return data

    def songs(self, name):
        return [s for s in self.get("/library")["songs"] if s["name"] == name]

    def song(self, name, seconds=60):
        """The song of that name once Magpie's library lists it."""
        deadline = time.time() + seconds
        while True:
            found = self.songs(name)
            if found:
                return found[0]
            if time.time() > deadline:
                raise AssertionError(f"Magpie's library never listed {name!r}")
            time.sleep(0.5)

    def folders(self):
        return self.get("/folders")["folders"]

    def songs_folder(self):
        return Path(next(f["path"] for f in self.folders() if f["audio_default"]))

    def settings(self):
        return self.get("/settings")


def held_copies(server, file_name):
    """The copies Magpie keeps for Undo of a deleted file with this name."""
    found = []
    for folder in server.folders():
        hold = Path(folder["path"]) / ".magpie-deleted"
        if hold.is_dir():
            found += [place / file_name for place in hold.iterdir() if (place / file_name).is_file()]
    return found


def forget(server, names, files=()):
    """Remove every song named in names as Magpie does, then what that leaves."""
    names = set(names)
    for name in names:
        ids = [s["id"] for s in server.songs(name)]
        if ids:
            server.call("POST", "/activity", {"kind": "delete", "ids": ids, "wait": True})
    for name in names:
        for ext in ("mp3", "mp4"):
            for held in held_copies(server, f"{name}.{ext}"):
                held.unlink()
                try:
                    held.parent.rmdir()
                except OSError:
                    pass
    for path in files:
        path = Path(path)
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    with sqlite3.connect(str(APP_DIRS.activity_db)) as db:
        rows = db.execute("SELECT id, names FROM activity").fetchall()
        mine = [row_id for row_id, listed in rows if names & set(json.loads(listed))]
        db.executemany("DELETE FROM activity WHERE id = ?", [(i,) for i in mine])
    with sqlite3.connect(str(APP_DIRS.jobs_db)) as db:
        rows = db.execute("SELECT id, name, record FROM jobs").fetchall()
        mine = []
        for job_id, name, record in rows:
            entries = (json.loads(record) or {}).get("entries") if record else None
            titles = {e.get("title") for e in entries or []}
            if name in names or names & titles:
                mine.append(job_id)
        db.executemany("DELETE FROM jobs WHERE id = ?", [(i,) for i in mine])
    for name in names:
        ib_delete(name)
