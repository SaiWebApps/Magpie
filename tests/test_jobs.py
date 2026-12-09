#!/usr/bin/env python3
"""The download queue, the iBroadcast backup, and real downloads.

Each test starts the real server (tests/isolated_server.py) on a spare port with
all state in a temporary MAGPIE_HOME, and talks to it with http.client, which
connects directly rather than through any proxy. Every stash downloads from
YouTube with the app's bundled tools, and a backup goes to the iBroadcast test
account (tests/ibroadcast_login.py); each test deletes the tracks it sent.
"""

import hashlib
from contextlib import closing, contextmanager
from contextvars import ContextVar
import http.client
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVE = HERE / "isolated_server.py"
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import ibroadcast_login  # noqa: E402
import magpie_ibroadcast  # noqa: E402
import magpie_paths  # noqa: E402
import magpie_server  # noqa: E402
import magpie_tools  # noqa: E402

# Real YouTube links, chosen for being short and long-lived.
ZOO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"             # "Me at the zoo", 19 s
ZOO_TITLE = "Me at the zoo"
BUNNY = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"           # Big Buck Bunny, 10 min
SONG = "https://www.youtube.com/watch?v=3BFTio5296w"            # a YouTube Music track, with artist and album
GONE = "https://www.youtube.com/watch?v=xxxxxxxxxxx"            # no such video
PLAYLIST = "https://www.youtube.com/playlist?list=PLKT_OGlqzvdA"  # "Me at the zoo", 7 short videos
TINY_PLAYLIST = "https://www.youtube.com/playlist?list=UU4QobU6STFB0P71PMvOGN5A"  # jawed's uploads: one video

# The app runs without the proxy a shell may route through, and so do these
# tests and their servers.
for _name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy",
              "NO_PROXY", "no_proxy"):
    os.environ.pop(_name, None)

APP_DIRS = magpie_paths.Dirs(env={k: v for k, v in os.environ.items() if k != "MAGPIE_HOME"})
# The app's own bundled tools, which make test installs before it runs.
TOOLS = magpie_tools.tool_paths(APP_DIRS.bin)

# Every track a test sends to iBroadcast carries this in its title, so a test
# only ever finds, and deletes, its own; tests running side by side each have
# their own.
RUN = f"MagpieTest_{time.strftime('%m%d_%H%M%S')}_{os.getpid()}"
verified_login = {}
# Code run inside a test process must never fall back to the app's own login,
# such as a backup still running after its test put the paths back.
magpie_ibroadcast.TOKEN_PATH = Path(tempfile.gettempdir()) / f"{RUN}-no-login" / "ibroadcast-token.json"


def ib_token():
    """Workers use the exact token checked by the parent. Standalone tests
    verify their own token before giving it to a helper or isolated server."""
    if not verified_login:
        verified_login.update(ibroadcast_login.load())
    return dict(verified_login)


def ib_tracks(title, trashed=False):
    """The ids of the iBroadcast tracks titled exactly title."""
    tracks = magpie_ibroadcast.decode_table(magpie_ibroadcast.fetch_library(ib_token()).get("tracks"))
    return sorted(tid for tid, row in tracks.items()
                  if (row.get("title") or "").strip() == title and (trashed or not row.get("trashed")))


def ib_listed(title):
    """ib_tracks, printed as proof that iBroadcast holds them."""
    ids = ib_tracks(title)
    print(f"\n  iBroadcast: {title} is track {', '.join(map(str, ids)) or 'none'}", end="")
    return ids


TRASH_LOCK = APP_DIRS.cache / "tests" / "ibroadcast-trash.sqlite3"
_holding_trash = ContextVar("holding_ibroadcast_trash", default=False)


@contextmanager
def ibroadcast_trash():
    """Only one local test process may rely on or empty the account trash.

    An SQLite writer lock also covers simultaneous make test-one runs. Closing
    the connection (including on process exit) releases it. The database stores
    no credentials or music. Nested cleanup uses the lock the test already owns.
    """
    if _holding_trash.get():
        yield
        return
    TRASH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(TRASH_LOCK, timeout=600)) as db:
        db.execute("BEGIN IMMEDIATE")
        held = _holding_trash.set(True)
        try:
            yield
        finally:
            _holding_trash.reset(held)


def ib_delete(title, wait=0):
    """Delete every track titled exactly title, trashed or not, waiting up to
    wait seconds for one to appear."""
    deadline = time.time() + wait
    while True:
        with ibroadcast_trash():
            ids = ib_tracks(title, trashed=True)
            if ids:
                magpie_ibroadcast.delete_tracks(ids, ib_token())
                print(f"\n  iBroadcast: deleted {title} (track {', '.join(map(str, ids))})", end="")
        if ids or time.time() >= deadline:
            return
        time.sleep(5)


@ibroadcast_trash()
def not_test_songs_in_trash():
    """Titles in iBroadcast's trash that aren't a test's songs. Deleting a
    track for good empties the whole trash, so tests must not run while
    the person has songs of their own there."""
    library = magpie_ibroadcast.fetch_library(ib_token())
    tracks, trash = (magpie_ibroadcast.decode_table(library.get(name)) for name in ("tracks", "trash"))
    trashed = {int(t) for row in trash.values() for t in (row.get("tracks") or [])}
    trashed |= {tid for tid, row in tracks.items() if row.get("trashed")}
    titles = [((tracks.get(tid) or {}).get("title") or f"track {tid}").strip() for tid in sorted(trashed)]
    return [t for t in titles if not t.startswith("MagpieTest_")]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def shown(path):
    """How the server names a folder in its messages."""
    return magpie_server.folder_label(Path(path))


def video_id(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["v"][0]


def probe(path):
    done = subprocess.run([str(TOOLS["ffprobe"]), "-v", "error", "-show_entries",
                           "format=duration:format_tags:stream=codec_type,codec_name,height", "-of", "json", str(path)],
                          capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


def length(path):
    """Seconds of media in the file, as ffprobe reads it; prints it as proof of a real download."""
    seconds = float(probe(path)["format"]["duration"])
    print(f"\n  real file: {Path(path).name} ({seconds:.1f} s, {Path(path).stat().st_size} bytes)", end="")
    return seconds


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


class Server:
    """One isolated server process. Several can share a temp dir in turn,
    which is how the restart test hands a job database to a second run.

    ibroadcast gives the server a copy of the test iBroadcast login and turns
    backup on; backup alone sets backup either way, with no login."""

    def __init__(self, tmp, ibroadcast=False, backup=None, env=None):
        self.tmp = Path(tmp)
        config = self.tmp / "config.json"
        if not config.exists():
            config.write_text(json.dumps({
                "audio_dir": str(self.tmp / "audio"),
                "video_dir": str(self.tmp / "video"),
                "ibroadcast_upload": ibroadcast if backup is None else backup,
            }))
        if ibroadcast:
            login = self.tmp / "ibroadcast-token.json"
            login.write_text(json.dumps(ib_token()))
            login.chmod(0o600)
        for attempt in range(3):
            self.port = free_port()
            full_env = dict(os.environ, MAGPIE_HOME=str(self.tmp), MAGPIE_TEST_PORT=str(self.port))
            for key in ("MAGPIE_TEST_CONFIRM_TIMEOUT", "BEETSDIR"):
                full_env.pop(key, None)
            full_env.update(env or {})
            self.proc = subprocess.Popen([sys.executable, str(SERVE)], env=full_env,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.time() + 20
            started = False
            while True:
                try:
                    status, _ = self.call("GET", "/health")
                    if status == 200:
                        started = True
                        break
                except OSError:
                    pass
                if self.proc.poll() is not None:
                    break
                if time.time() > deadline:
                    self.kill()
                    break
                time.sleep(0.1)
            if started:
                break
            self.kill()
            if attempt == 2:
                tail = ""
                if self.log_path.is_file():
                    tail = "\n" + "\n".join(self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:])
                raise RuntimeError(f"test server did not start; see {self.log_path}{tail}")
        self.token = self.call("GET", "/token")[1]["token"]

    @property
    def log_path(self):
        return self.tmp / "logs" / "magpie.log"

    def connect(self, timeout=120):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def call(self, method, path, body=None, auth=True):
        conn = self.connect()
        headers = {}
        if auth and getattr(self, "token", None):
            headers["Authorization"] = "Bearer " + self.token
        data = None
        if body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, (json.loads(raw) if raw else None)

    def open_stream(self, method, path, body=None):
        conn = self.connect(timeout=1200)
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        return conn, conn.getresponse()

    def stream(self, method, path, body=None):
        """Every NDJSON message until the server ends the stream."""
        conn, resp = self.open_stream(method, path, body)
        messages = []
        while True:
            line = resp.readline()
            if not line:
                break
            if line.strip():
                messages.append(json.loads(line))
        conn.close()
        return messages

    def wait_for(self, job_id, predicate, seconds=900, stop_on_failed=True):
        deadline = time.time() + seconds
        job = None
        while time.time() < deadline:
            status, job = self.call("GET", f"/jobs/{job_id}")
            if status == 200:
                if predicate(job):
                    return job
                if stop_on_failed and job.get("state") == "failed":
                    raise AssertionError(f"job {job_id} failed before reaching expected state: {job}")
            time.sleep(0.1)
        raise AssertionError(f"job {job_id} never reached the expected state; last: {job}")

    def kill(self):
        """End the server at once, with no cleanup (TerminateProcess on Windows)."""
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(10)


def phases(messages):
    return [m.get("phase", m["type"]) for m in messages]


def finished(job):
    return job["state"] in ("done", "failed")


class ServerTestCase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="magpie-test-"))
        self.servers = []

    def tearDown(self):
        if not self._outcome.success:
            for server in self.servers:
                if server.log_path.is_file():
                    lines = server.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    print(f"\n  ---- the end of {server.log_path} ----\n  " + "\n  ".join(lines[-40:]))
        for server in self.servers:
            server.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, tmp=None, **kwargs):
        server = Server(tmp or self.tmp, **kwargs)
        self.servers.append(server)
        return server

    def sends(self, title, wait=0):
        """title is a track this test sends to iBroadcast: deleted when the test ends."""
        self.addCleanup(ib_delete, title, wait)
        return title

    def create(self, server, url, name, **extra):
        body = {"url": url, "name": name, "format": "mp3"}
        body.update(extra)
        return server.call("POST", "/jobs", body)

    def stash(self, server, url, name):
        _, job = self.create(server, url, name)
        return server.stream("GET", f"/jobs/{job['id']}/events")

    def files(self, name):
        audio = self.tmp / "audio"
        return sorted(p.name for p in audio.iterdir() if p.stem == name) if audio.exists() else []

    def details(self, server, url):
        status, body = server.call("POST", "/link/details", {"url": url})
        self.assertEqual(status, 200)
        return body


class JobQueueTests(ServerTestCase):

    def test_connection_is_direct(self):
        """No proxy between test and server: the response carries exactly the
        headers http.server writes, with a single Date header."""
        server = self.start()
        conn = server.connect()
        conn.request("GET", "/health")
        resp = conn.getresponse()
        resp.read()
        conn.close()
        names = [k.lower() for k, _ in resp.getheaders()]
        self.assertEqual(names.count("date"), 1)
        self.assertEqual(resp.getheader("Server").split(" ")[0], "Magpie/2.0-http")

    def test_create_job_answers_at_once_and_saves_it(self):
        server = self.start()
        started = time.time()
        status, job = self.create(server, ZOO, "Quick")
        elapsed = time.time() - started
        self.assertEqual(status, 202)
        self.assertLess(elapsed, 2.0, f"POST /jobs took {elapsed:.3f}s")
        self.assertIn(job["state"], ("queued", "running"))
        db = sqlite3.connect(str(self.tmp / "jobs.sqlite3"))
        row = db.execute("SELECT name, format, key FROM jobs WHERE id = ?", (job["id"],)).fetchone()
        db.close()
        self.assertEqual(row, ("Quick", "mp3", "video:" + video_id(ZOO)))

    def test_events_deliver_every_stage_in_order(self):
        server = self.start(ibroadcast=True)
        name = self.sends(f"{RUN}_Stages")
        messages = self.stash(server, ZOO, name)
        seen = phases(messages)
        order = [p for p in seen if p in ("starting", "downloading", "extracting",
                                          "backing_up", "confirming", "done")]
        collapsed = [p for i, p in enumerate(order) if i == 0 or order[i - 1] != p]
        self.assertEqual(collapsed, ["starting", "downloading", "extracting",
                                     "backing_up", "confirming", "done"])
        percents = [m["percent"] for m in messages if m.get("phase") == "downloading"]
        self.assertEqual(percents, sorted(percents))
        self.assertTrue(all(0 <= p <= 100 for p in percents), percents)
        done = messages[-1]
        self.assertTrue(done["ok"], done)
        self.assertNotIn("backup_status", done)
        self.assertEqual(done["message"], f"Saved to {shown(self.tmp / 'audio')} · backed up to iBroadcast")
        self.assertEqual(done["path"], str(self.tmp / "audio" / f"{name}.mp3"))
        self.assertEqual(self.files(name), [f"{name}.mp3"])
        self.assertAlmostEqual(length(self.tmp / "audio" / f"{name}.mp3"), 19, delta=3)
        self.assertEqual(len(ib_listed(name)), 1)

    def test_a_download_needs_nothing_but_the_bundled_tools(self):
        """With PATH holding only the system folders, no Homebrew or other
        yt-dlp or ffmpeg can be the one that runs."""
        system_path = os.pathsep.join(["/usr/bin", "/bin"]) if sys.platform != "win32" \
            else os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        server = self.start(env={"PATH": system_path})
        _, job = server.call("POST", "/jobs", {"url": ZOO, "format": "mp3", "playlist": False,
                                               "record": {"title": "MagpieTest_MeAtTheZoo", "album": "MagpieTest"}})
        done = server.stream("GET", f"/jobs/{job['id']}/events")[-1]
        self.assertTrue(done["ok"], done.get("error"))
        path = self.tmp / "audio" / "MagpieTest_MeAtTheZoo.mp3"
        info = probe(path)
        tags = {k.lower(): v for k, v in info["format"]["tags"].items()}
        self.assertEqual((tags.get("album"), tags.get("title")), ("MagpieTest", "MagpieTest_MeAtTheZoo"))
        self.assertEqual(tags.get("comment"), ZOO)
        self.assertNotIn("track", tags)
        self.assertEqual([s["codec_name"] for s in info["streams"] if s["codec_type"] == "audio"], ["mp3"])
        self.assertAlmostEqual(length(path), 19, delta=3)

    def test_leaving_the_page_does_not_stop_the_job(self):
        server = self.start()
        _, job = self.create(server, ZOO, "Leave")
        conn, resp = server.open_stream("GET", f"/jobs/{job['id']}/events")
        first = json.loads(resp.readline())
        self.assertEqual(first["type"], "progress")
        conn.close()                     # the tab goes away mid-download
        self.assertEqual(server.wait_for(job["id"], finished)["state"], "done")
        self.assertEqual(self.files("Leave"), ["Leave.mp3"])

    def test_restart_resumes_and_uploads_once(self):
        name = self.sends(f"{RUN}_Resume")
        first = self.start(ibroadcast=True)
        _, job = self.create(first, BUNNY, name)
        first.wait_for(job["id"], lambda j: j["message"].get("phase") in ("downloading", "extracting"))
        first.kill()                    # crash mid-download, no cleanup

        second = self.start(ibroadcast=True)
        done = second.wait_for(job["id"], finished)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["message"]["message"], f"Saved to {shown(self.tmp / 'audio')} · backed up to iBroadcast")
        self.assertEqual(self.files(name), [f"{name}.mp3"])
        self.assertAlmostEqual(length(self.tmp / "audio" / f"{name}.mp3"), 635, delta=15)
        self.assertEqual(len(ib_listed(name)), 1)
        log = second.log_path.read_text(encoding="utf-8")
        self.assertIn(f"resuming 1 job(s) left unfinished by the last run: ['{job['id']}']", log)

    def test_page_finds_its_jobs_by_video_and_playlist(self):
        server = self.start()
        _, video = self.create(server, ZOO, "Found")
        _, playlist = server.call("POST", "/jobs", {"url": PLAYLIST, "name": "List", "format": "mp3", "playlist": True})
        page = f"https://www.youtube.com/watch?v={video_id(ZOO)}&t=42&list=PLKT_OGlqzvdA&index=3"
        status, found = server.call("GET", "/jobs?url=" + urllib.parse.quote(page, safe=""))
        self.assertEqual(status, 200)
        self.assertEqual(found["video"]["id"], video["id"])
        self.assertEqual(found["playlist"]["id"], playlist["id"])
        other = urllib.parse.quote(BUNNY, safe="")
        self.assertEqual(server.call("GET", "/jobs?url=" + other)[1], {"video": None, "playlist": None})

    def test_failure_is_reported_and_saved(self):
        server = self.start()
        _, job = self.create(server, GONE, "Broken")
        done = server.stream("GET", f"/jobs/{job['id']}/events")[-1]
        self.assertFalse(done["ok"])
        self.assertEqual(done["error"], magpie_server.YOUTUBE_REFUSED)
        self.assertEqual(done["action"], "retry")
        self.assertEqual(server.call("GET", f"/jobs/{job['id']}")[1]["state"], "failed")

    def test_playlist_saves_every_song_under_its_own_name(self):
        server = self.start()
        entries = self.details(server, PLAYLIST)["entries"]
        _, job = server.call("POST", "/jobs", {"url": PLAYLIST, "name": "Mix", "format": "mp3", "playlist": True})
        messages = server.stream("GET", f"/jobs/{job['id']}/events")
        counts = [(m["current"], m["total"]) for m in messages if m.get("phase") == "playlist_item"]
        self.assertEqual(counts[-1], (len(entries), len(entries)))
        self.assertTrue(messages[-1]["ok"], messages[-1])
        self.assertEqual(messages[-1]["message"], f"Saved {len(entries)} songs to audio › Mix")
        saved = sorted((self.tmp / "audio" / "Mix").iterdir())
        self.assertEqual(len(saved), len(entries), [p.name for p in saved])
        titles = sorted({k.lower(): v for k, v in probe(p)["format"]["tags"].items()}["title"] for p in saved)
        self.assertEqual(titles, sorted(e["title"] for e in entries))
        names = {p.name for p in saved}
        self.assertIn("Me at the zoo.mp3", names)
        self.assertIn("Me at the Zoo (2).mp3", names)      # one name in any case is one file on a Mac

    def test_stash_without_a_name_takes_the_video_title(self):
        server = self.start()
        status, job = self.create(server, ZOO, "")
        self.assertEqual(status, 202)
        done = server.wait_for(job["id"], finished)
        self.assertEqual((done["state"], done["name"]), ("done", ZOO_TITLE))
        self.assertEqual(self.files(ZOO_TITLE), [f"{ZOO_TITLE}.mp3"])

    def test_playlist_without_a_name_is_named_after_the_playlist(self):
        server = self.start()
        expected = self.details(server, TINY_PLAYLIST)
        _, job = server.call("POST", "/jobs", {"url": TINY_PLAYLIST, "name": "", "format": "mp3", "playlist": True})
        done = server.wait_for(job["id"], finished)
        self.assertEqual((done["state"], done["name"]), ("done", expected["title"]))
        self.assertTrue((self.tmp / "audio" / f"{expected['entries'][0]['title']}.mp3").is_file())

    def test_recent_lists_running_and_failed_until_retried(self):
        server = self.start()
        _, failed = self.create(server, GONE, "Broken")
        server.wait_for(failed["id"], lambda j: j["state"] == "failed")
        _, running = self.create(server, BUNNY, "Slow")
        status, body = server.call("GET", "/jobs/recent")
        self.assertEqual(status, 200)
        self.assertEqual([j["id"] for j in body["jobs"]], [failed["id"], running["id"]])
        _, again = self.create(server, GONE, "Broken")      # Try Again
        ids = [j["id"] for j in server.call("GET", "/jobs/recent")[1]["jobs"]]
        self.assertNotIn(failed["id"], ids)
        self.assertIn(again["id"], ids)
        self.assertEqual(server.call("GET", "/jobs/recent", auth=False)[0], 401)

    def test_jobs_need_the_token(self):
        server = self.start()
        _, job = self.create(server, ZOO, "Auth")
        self.assertEqual(server.call("GET", f"/jobs/{job['id']}", auth=False)[0], 401)
        self.assertEqual(server.call("POST", "/jobs", {"url": "x"}, auth=False)[0], 401)

    def test_link_title_names_the_video_or_playlist(self):
        server = self.start()
        status, body = server.call("POST", "/link/title", {"url": ZOO + "&list=PLKT_OGlqzvdA"})
        self.assertEqual((status, body), (200, {"title": ZOO_TITLE, "playlist": False}))
        status, body = server.call("POST", "/link/title", {"url": PLAYLIST})
        self.assertEqual((status, body), (200, {"title": "Me at the zoo", "playlist": True}))
        status, body = server.call("POST", "/link/title", {"url": GONE})
        self.assertEqual((status, body["title"]), (200, ""))
        self.assertEqual(server.call("POST", "/link/title", {"url": ""})[0], 400)
        self.assertEqual(server.call("POST", "/link/title", {"url": "x"}, auth=False)[0], 401)

    def record_job(self, server, url, record, format="mp3"):
        _, job = server.call("POST", "/jobs", {"url": url, "format": format, "playlist": False, "record": record})
        return job, server.stream("GET", f"/jobs/{job['id']}/events")[-1]

    def test_the_name_rule_names_a_file_from_its_record(self):
        server = self.start()
        rule = [{"field": "album"}, {"text": "_"}, {"field": "title"}]
        self.assertEqual(server.call("POST", "/settings", {"name_rule": rule})[1]["name_rule"], rule)
        job, done = self.record_job(server, ZOO, {"title": "Track One", "album": "My Album"})
        self.assertTrue(done["ok"], done)
        self.assertEqual(job["name"], "My Album_Track One")
        self.assertEqual(self.files("My Album_Track One"), ["My Album_Track One.mp3"])
        job, done = self.record_job(server, ZOO, {"title": "Solo"})
        self.assertEqual(job["name"], "Solo")
        status, body = server.call("POST", "/stash/preview", {"format": "mp3", "record": {"title": "Solo", "album": "AC"}})
        self.assertEqual((status, body["places"]), (200, ["audio/AC_Solo.mp3"]))
        server.call("POST", "/settings", {"album_folders": True})
        status, body = server.call("POST", "/stash/preview", {"format": "mp3", "record": {"title": "Solo", "album": "AC"}})
        self.assertEqual(body["places"], ["audio/AC/AC_Solo.mp3"])
        self.assertEqual(server.call("POST", "/settings", {"name_rule": [{"text": "_"}]})[1]["name_rule"], rule)
        # A track number is written into the file but never names it.
        self.assertEqual(server.call("POST", "/settings", {"name_rule": [{"field": "track"}]})[1]["name_rule"], rule)

    def test_video_size_limits_the_download(self):
        server = self.start()
        self.assertEqual(server.call("POST", "/settings", {"video_max_height": 720})[1]["video_max_height"], 720)
        self.assertEqual(server.call("POST", "/settings", {"video_max_height": 999})[1]["video_max_height"], 720)
        _, job = self.create(server, SONG, "Clip", format="mp4")
        done = server.stream("GET", f"/jobs/{job['id']}/events")[-1]
        self.assertTrue(done["ok"], done)
        clip = self.tmp / "video" / "Clip.mp4"
        heights = [s["height"] for s in probe(clip)["streams"] if s["codec_type"] == "video"]
        self.assertEqual(heights, [720])
        length(clip)
        self.stash(server, ZOO, "Song")                      # the size limit is for video only
        streams = probe(self.tmp / "audio" / "Song.mp3")["streams"]
        self.assertEqual([s["codec_name"] for s in streams if s["codec_type"] == "audio"], ["mp3"])

    def test_delete_from_ibroadcast_is_on_until_turned_off(self):
        server = self.start()
        self.assertTrue(server.call("GET", "/settings")[1]["ibroadcast_delete"])
        self.assertFalse(server.call("POST", "/settings", {"ibroadcast_delete": False})[1]["ibroadcast_delete"])
        self.assertFalse(server.call("GET", "/settings")[1]["ibroadcast_delete"])

    def test_stash_buttons_show_once_a_youtube_page_asks(self):
        server = self.start()
        self.assertFalse(server.call("GET", "/settings")[1]["stash_buttons"])
        self.assertEqual(server.call("GET", "/jobs?url=" + urllib.parse.quote(ZOO, safe=""))[0], 200)
        self.assertTrue(server.call("GET", "/settings")[1]["stash_buttons"])

    def test_stash_into_a_folder_inside_a_library_folder(self):
        server = self.start()
        inside = self.tmp / "audio" / "Soundtracks"
        inside.mkdir(parents=True)
        status, job = self.create(server, ZOO, "Inside", folder=str(inside))
        self.assertEqual(status, 202, job)
        done = server.stream("GET", f"/jobs/{job['id']}/events")[-1]
        self.assertTrue(done["ok"], done)
        self.assertTrue((inside / "Inside.mp3").is_file())

    def test_a_folder_chosen_outside_the_library_joins_it(self):
        server = self.start()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        status, job = self.create(server, ZOO, "Out", folder=str(elsewhere))
        self.assertEqual(status, 202, job)
        self.assertIn(str(elsewhere), [f["path"] for f in server.call("GET", "/folders")[1]["folders"]])
        self.assertTrue(server.stream("GET", f"/jobs/{job['id']}/events")[-1]["ok"])
        self.assertTrue((elsewhere / "Out.mp3").is_file())


class IBroadcastBackupTests(ServerTestCase):
    """✅ means iBroadcast lists the file; every other outcome says why not."""

    def first_download(self, name):
        """What stashing ZOO as name saves, from a separate first run with no backup."""
        other = Path(tempfile.mkdtemp(prefix="magpie-first-"))
        self.addCleanup(shutil.rmtree, other, True)
        server = self.start(tmp=other, backup=False)
        _, job = self.create(server, ZOO, name)
        self.assertTrue(server.stream("GET", f"/jobs/{job['id']}/events")[-1]["ok"])
        server.kill()
        return other / "audio" / f"{name}.mp3"

    def test_backup_off_says_so(self):
        server = self.start(backup=False)
        done = self.stash(server, ZOO, "Off")[-1]
        self.assertTrue(done["ok"])
        self.assertNotIn("backup_status", done)
        self.assertEqual(done["message"], f"Saved to {shown(self.tmp / 'audio')}")

    def test_missing_login_warns(self):
        server = self.start(backup=True)          # on, but no login stored
        done = self.stash(server, ZOO, "NoLogin")[-1]
        self.assertTrue(done["ok"])
        self.assertEqual(done["backup_status"], "no_login")
        self.assertEqual(done["backup_action"], "connect_ibroadcast")
        self.assertEqual(done["backup_error"], "Not backed up: Magpie isn't connected to iBroadcast.")
        self.assertEqual(done["message"], f"Saved to {shown(self.tmp / 'audio')} · not backed up")

    def test_an_upload_not_listed_in_time_warns(self):
        name = self.sends(f"{RUN}_NotYet", wait=300)
        server = self.start(ibroadcast=True, env={"MAGPIE_TEST_CONFIRM_TIMEOUT": "0"})
        messages = self.stash(server, ZOO, name)
        done = messages[-1]
        self.assertIn("confirming", phases(messages))
        self.assertTrue(done["ok"])
        self.assertEqual(done["backup_status"], "unconfirmed")
        self.assertIn("Magpie keeps checking", done["backup_error"])
        self.assertEqual(done["message"], f"Saved to {shown(self.tmp / 'audio')} · waiting for iBroadcast to show it")

    def test_a_song_already_in_ibroadcast_is_not_sent_again(self):
        name = self.sends(f"{RUN}_Have")
        server = self.start(ibroadcast=True)
        first = self.stash(server, ZOO, name)[-1]
        self.assertEqual(first["message"], f"Saved to {shown(self.tmp / 'audio')} · backed up to iBroadcast")
        again = self.stash(server, ZOO, name)[-1]
        self.assertEqual(again["message"], f"Saved to {shown(self.tmp / 'audio')} · already in iBroadcast")
        self.assertEqual(len(ib_listed(name)), 1)

    def test_sent_long_ago_but_never_listed_is_sent_again(self):
        """Magpie's own record alone does not count as 'already there'."""
        name = self.sends(f"{RUN}_Lost")
        (self.tmp / "ibroadcast-sent.json").write_text(json.dumps({md5(self.first_download(name)): 0}))
        server = self.start(ibroadcast=True)
        done = self.stash(server, ZOO, name)[-1]
        self.assertEqual(done["message"], f"Saved to {shown(self.tmp / 'audio')} · backed up to iBroadcast")
        self.assertEqual(len(ib_listed(name)), 1)

    def test_sent_moments_ago_is_waited_for_not_sent_twice(self):
        name = self.sends(f"{RUN}_Fresh")
        earlier = self.first_download(name)
        (self.tmp / "ibroadcast-sent.json").write_text(json.dumps({md5(earlier): time.time()}))
        server = self.start(ibroadcast=True)
        _, job = self.create(server, ZOO, name)
        server.wait_for(job["id"], lambda j: j["message"].get("phase") == "confirming")
        self.assertEqual(ib_tracks(name), [], "a file sent moments ago must not be sent again")
        # The earlier copy arrives in iBroadcast while the server waits for it.
        magpie_ibroadcast.upload_file(earlier, ib_token())
        done = server.wait_for(job["id"], finished)
        self.assertEqual(done["message"]["message"], f"Saved to {shown(self.tmp / 'audio')} · backed up to iBroadcast")
        self.assertEqual(len(ib_listed(name)), 1)
