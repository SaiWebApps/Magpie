#!/usr/bin/env python3
"""The server's endpoints the other test files never call: a link's details,
the duplicate check behind the Stash form, every setting, the iBroadcast
connection, the scripts the server hands out, the sign-in pass, which pages
may call the server, and how it answers a request it can't use.

Each test runs the real server (tests/isolated_server.py) with all state in a
temporary MAGPIE_HOME, as in test_jobs.
"""

import json
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from test_jobs import GONE, PLAYLIST, SONG, ZOO, ZOO_TITLE, ServerTestCase

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import magpie_ibroadcast  # noqa: E402
import magpie_library  # noqa: E402
import magpie_server  # noqa: E402

DEFAULT_SETTINGS = {
    "ibroadcast_upload": False, "ibroadcast_delete": True, "ibroadcast_delete_when": "now",
    "name_rule": [{"field": "title"}], "album_folders": False, "stash_format": "mp3",
    "video_max_height": 0, "stash_buttons": False,
}


def raw(server, method, path, body=None, headers=None, auth=True):
    """A request sent exactly as given: (status, headers, body bytes)."""
    conn = server.connect()
    sent = dict(headers or {})
    if auth:
        sent["Authorization"] = "Bearer " + server.token
    conn.request(method, path, body=body, headers=sent)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data


class LinkDetailsTests(ServerTestCase):
    """What YouTube itself says about real links."""

    def details(self, server, url):
        return server.call("POST", "/link/details", {"url": url})

    def test_a_youtube_music_song_carries_its_artist_and_album(self):
        server = self.start()
        status, body = self.details(server, SONG + "&list=PLKT_OGlqzvdA")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"playlist": False, "title": "Never Gonna Give You Up (2022 Remaster)",
                                "artist": "Rick Astley", "album": "Whenever You Need Somebody", "track": 0})

    def test_a_plain_video_has_only_a_title(self):
        server = self.start()
        _, body = self.details(server, ZOO)
        self.assertEqual(body, {"playlist": False, "title": ZOO_TITLE, "artist": "", "album": "", "track": 0})

    def test_a_playlist_lists_its_videos_as_watch_links(self):
        server = self.start()
        status, body = self.details(server, PLAYLIST)
        self.assertEqual((status, body["playlist"], body["title"]), (200, True, "Me at the zoo"))
        entries = body["entries"]
        self.assertEqual([e["track"] for e in entries], list(range(1, len(entries) + 1)))
        self.assertGreater(len(entries), 1)
        for entry in entries:
            link = urllib.parse.urlsplit(entry["url"])
            self.assertEqual((link.scheme, link.netloc, link.path), ("https", "www.youtube.com", "/watch"), entry)
            self.assertEqual(len(urllib.parse.parse_qs(link.query)["v"][0]), 11, entry)
        self.assertEqual(entries[0]["title"], ZOO_TITLE)

    def test_a_link_youtube_refuses_has_no_details(self):
        server = self.start()
        self.assertEqual(self.details(server, GONE), (200, {}))

    def test_a_link_is_required_and_so_is_the_pass(self):
        server = self.start()
        self.assertEqual(server.call("POST", "/link/details", {"url": "  "})[0], 400)
        self.assertEqual(server.call("POST", "/link/details", {})[0], 400)
        self.assertEqual(server.call("POST", "/link/details", {"url": "x"}, auth=False)[0], 401)


class StashPreviewTests(ServerTestCase):
    """found_in tells the Stash form to ask before saving a second copy."""

    def preview(self, server, title, format="mp3", **extra):
        body = {"format": format, "record": {"title": title}}
        body.update(extra)
        return server.call("POST", "/stash/preview", body)

    def file(self, *parts):
        path = self.tmp.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    def uploaded(self, *names):
        (self.tmp / "ibroadcast-names.json").write_text(json.dumps(list(names)))

    def test_a_new_song_is_found_nowhere(self):
        server = self.start()
        status, body = self.preview(server, "Fresh")
        self.assertEqual((status, body), (200, {"places": ["audio/Fresh.mp3"], "found_in": [], "name": "Fresh"}))

    def test_a_file_of_that_name_on_this_mac(self):
        server = self.start()
        self.file("audio", "Dupe.mp3")
        self.assertEqual(self.preview(server, "Dupe")[1]["found_in"], ["local"])

    def test_a_song_sent_to_ibroadcast_before(self):
        server = self.start()
        self.uploaded("Online")
        self.assertEqual(self.preview(server, "Online")[1]["found_in"], ["ibroadcast"])

    def test_both_places(self):
        server = self.start()
        self.file("audio", "Both.mp3")
        self.uploaded("Both")
        self.assertEqual(self.preview(server, "Both")[1]["found_in"], ["local", "ibroadcast"])

    def test_a_video_is_never_in_ibroadcast(self):
        server = self.start()
        self.uploaded("Clip")
        self.assertEqual(self.preview(server, "Clip", "mp4")[1], {"places": ["video/Clip.mp4"], "found_in": [], "name": "Clip"})
        self.file("video", "Clip.mp4")
        self.assertEqual(self.preview(server, "Clip", "mp4")[1]["found_in"], ["local"])

    def test_an_album_folder_is_where_it_looks(self):
        server = self.start()
        server.call("POST", "/settings", {"album_folders": True})
        self.file("audio", "AC", "Solo.mp3")
        status, body = server.call("POST", "/stash/preview", {"format": "mp3", "record": {"title": "Solo", "album": "AC"}})
        self.assertEqual((status, body["places"], body["found_in"]), (200, ["audio/AC/Solo.mp3"], ["local"]))
        self.assertEqual(self.preview(server, "Solo")[1]["found_in"], [])

    def test_no_title_yet_checks_nothing(self):
        server = self.start()
        self.file("audio", "audio.mp3")
        self.uploaded("")
        self.assertEqual(self.preview(server, "")[1], {"places": ["audio/….mp3"], "found_in": [], "name": ""})

    def test_a_playlist_previews_each_file_and_checks_none(self):
        server = self.start()
        self.file("audio", "One.mp3")
        status, body = server.call("POST", "/stash/preview", {
            "format": "mp3", "playlist": True, "record": {"album": "Mix"},
            "entries": [{"url": "https://www.youtube.com/watch?v=a", "title": "One"},
                        {"url": "https://www.youtube.com/watch?v=b", "title": "Two"},
                        {"url": "javascript:alert(1)", "title": "Dropped"}]})
        self.assertEqual((status, body), (200, {"places": ["audio/One.mp3", "audio/Two.mp3"], "found_in": []}))

    def test_a_folder_that_isnt_there_is_refused(self):
        server = self.start()
        status, body = self.preview(server, "X", folder=str(self.tmp / "nowhere"))
        self.assertEqual((status, body["action"]), (400, "pick_folder"))


class SettingsTests(ServerTestCase):

    def save(self, server, changes):
        status, body = server.call("POST", "/settings", changes)
        self.assertEqual(status, 200)
        return body

    def test_the_defaults(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/settings"), (200, DEFAULT_SETTINGS))

    def test_switches_take_only_true_or_false(self):
        server = self.start()
        for key in ("ibroadcast_upload", "ibroadcast_delete", "album_folders"):
            self.assertIs(self.save(server, {key: True})[key], True, key)
            for wrong in ("yes", 1, None, [], {}):
                self.assertIs(self.save(server, {key: wrong})[key], True, (key, wrong))
            self.assertIs(self.save(server, {key: False})[key], False, key)
            self.assertIs(self.save(server, {key: 0})[key], False, key)

    def test_when_to_delete_from_ibroadcast(self):
        server = self.start()
        for when in magpie_library.DELETE_WHEN:
            self.assertEqual(self.save(server, {"ibroadcast_delete_when": when})["ibroadcast_delete_when"], when)
        for wrong in ("never", "", 1, None):
            self.assertEqual(self.save(server, {"ibroadcast_delete_when": wrong})["ibroadcast_delete_when"], "later")

    def test_audio_or_video(self):
        server = self.start()
        self.assertEqual(self.save(server, {"stash_format": "mp4"})["stash_format"], "mp4")
        for wrong in ("wav", "MP3", None, 3):
            self.assertEqual(self.save(server, {"stash_format": wrong})["stash_format"], "mp4")
        self.assertEqual(self.save(server, {"stash_format": "mp3"})["stash_format"], "mp3")

    def test_video_sizes(self):
        server = self.start()
        for height in (2160, 1440, 720, 1080):
            self.assertEqual(self.save(server, {"video_max_height": height})["video_max_height"], height)
        for wrong in (999, "720", 1080.5, True, False, None):
            self.assertEqual(self.save(server, {"video_max_height": wrong})["video_max_height"], 1080, wrong)
        self.assertEqual(self.save(server, {"video_max_height": 0})["video_max_height"], 0)

    def test_name_rules_are_cleaned(self):
        server = self.start()
        rule = [{"field": "artist"}, {"text": ' / - :*?"<>|\\\t'}, {"field": "title"}]
        self.assertEqual(self.save(server, {"name_rule": rule})["name_rule"],
                         [{"field": "artist"}, {"text": "  - "}, {"field": "title"}])
        long = [{"field": "album"}, {"text": "x" * 30}]
        self.assertEqual(self.save(server, {"name_rule": long})["name_rule"], [{"field": "album"}, {"text": "x" * 20}])
        twelve = [{"field": "title"}] + [{"text": "-"}] * 11
        self.assertEqual(self.save(server, {"name_rule": twelve})["name_rule"], twelve)

    def test_name_rules_that_cant_name_a_file_are_refused(self):
        server = self.start()
        good = [{"field": "title"}, {"text": "_"}, {"field": "album"}]
        self.save(server, {"name_rule": good})
        for wrong in ([], "title", [{"text": "only text"}], [{"field": "track"}], [{"field": "title", "text": "x"}],
                      [{"field": "title"}, {"text": "///"}], [{"field": "title"}, {"text": 5}], [{"field": "title"}, "x"],
                      [{"field": "title"}] + [{"text": "-"}] * 12, None):
            self.assertEqual(self.save(server, {"name_rule": wrong})["name_rule"], good, wrong)

    def test_buttons_seen_is_read_only_and_unknown_keys_are_ignored(self):
        server = self.start()
        config = json.loads((self.tmp / "config.json").read_text())
        config["youtube_player_client"] = "web"
        (self.tmp / "config.json").write_text(json.dumps(config))
        body = self.save(server, {"stash_buttons": True, "bogus": 1, "audio_dir": "/"})
        self.assertFalse(body["stash_buttons"])
        saved = json.loads((self.tmp / "config.json").read_text())
        self.assertEqual(saved["youtube_player_client"], "web")
        self.assertEqual(saved["audio_dir"], str(self.tmp / "audio"))
        self.assertNotIn("bogus", saved)
        self.assertNotIn("stash_buttons", saved)

    def test_settings_outlast_a_restart(self):
        first = self.start()
        self.save(first, {"stash_format": "mp4", "album_folders": True, "video_max_height": 720})
        first.kill()
        second = self.start()
        settings = second.call("GET", "/settings")[1]
        self.assertEqual((settings["stash_format"], settings["album_folders"], settings["video_max_height"]), ("mp4", True, 720))

    def test_settings_need_the_pass_and_a_json_object(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/settings", auth=False)[0], 401)
        self.assertEqual(server.call("POST", "/settings", {"album_folders": True}, auth=False)[0], 401)
        self.assertFalse(server.call("GET", "/settings")[1]["album_folders"])
        for body in (b"not json", b"[1, 2]", b"", b"\xff"):
            status, _, data = raw(server, "POST", "/settings", body, {"Content-Type": "application/json"})
            self.assertEqual((status, json.loads(data)), (400, {"error": "body must be a JSON object"}), body)


class IBroadcastEndpointTests(ServerTestCase):

    def test_no_login_means_not_connected(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/ibroadcast"), (200, {
            "account": "not_connected", "connecting": False, "url": "", "code": "", "message": ""}))
        self.assertEqual(server.call("GET", "/ibroadcast", auth=False)[0], 401)

    def test_disconnect_forgets_the_login_in_magpies_own_folder(self):
        server = self.start()
        stored = self.tmp / "ibroadcast-token.json"
        stored.write_text(json.dumps({"note": "not a usable login"}))
        self.assertEqual(server.call("POST", "/ibroadcast/disconnect", {}, auth=False)[0], 401)
        self.assertTrue(stored.exists())
        status, body = server.call("POST", "/ibroadcast/disconnect", {})
        self.assertEqual((status, body["account"], body["connecting"]), (200, "not_connected", False))
        self.assertFalse(stored.exists())
        self.assertEqual(server.call("POST", "/ibroadcast/disconnect", {})[0], 200)

    def test_pairing_without_a_login(self):
        server = self.start()
        self.assertEqual(server.call("POST", "/library/pair", {}, auth=False)[0], 401)
        status, body = server.call("POST", "/library/pair", {})
        if magpie_library.AVAILABLE:
            self.assertEqual((status, body["action"]), (502, "connect_ibroadcast"))
        else:
            self.assertEqual((status, body["action"]), (503, "restart"))


class ConnectionViewTests(unittest.TestCase):
    """How a stored login reads as connected, partly allowed or not, with the
    token path pointed at a temporary file."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="magpie-connection-"))
        self.saved = magpie_ibroadcast.TOKEN_PATH
        magpie_ibroadcast.TOKEN_PATH = self.tmp / "ibroadcast-token.json"

    def tearDown(self):
        magpie_ibroadcast.TOKEN_PATH = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def account(self, stored):
        if stored is not None:
            magpie_ibroadcast.TOKEN_PATH.write_text(stored if isinstance(stored, str) else json.dumps(stored))
        return magpie_ibroadcast.Connection().view()["account"]

    def test_states(self):
        every = magpie_ibroadcast.SCOPES
        self.assertEqual(self.account(None), "not_connected")
        self.assertEqual(self.account("{not json"), "not_connected")
        self.assertEqual(self.account({"refresh_token": "r"}), "not_connected")
        self.assertEqual(self.account({"access_token": "a", "scope": every}), "connected")
        self.assertEqual(self.account({"access_token": "a", "scope": every.split()}), "connected")
        self.assertEqual(self.account({"access_token": "a", "scope": "user.upload"}), "needs_permission")
        self.assertEqual(self.account({"access_token": "a"}), "needs_permission")

    def test_a_reset_while_waiting_keeps_the_code(self):
        connection = magpie_ibroadcast.Connection()
        connection.state, connection.url, connection.code = "waiting", "https://x", "ABCD"
        connection.reset()
        self.assertEqual((connection.state, connection.code), ("waiting", "ABCD"))
        connection.state, connection.message = "failed", "offline"
        connection.reset()
        self.assertEqual((connection.state, connection.message, connection.url), ("idle", "", ""))


class ServedScriptTests(ServerTestCase):
    """Tampermonkey installs and updates the buttons from these, with no pass."""

    def test_each_script_is_the_checkouts_own_file(self):
        server = self.start()
        for name in ("magpie.user.js", "stash_form.js"):
            status, headers, body = raw(server, "GET", "/" + name, auth=False)
            self.assertEqual(status, 200, name)
            self.assertEqual(body, (ROOT / name).read_bytes(), name)
            self.assertEqual(headers["content-type"], "application/javascript; charset=utf-8", name)
            self.assertEqual(headers["cache-control"], "no-store", name)


class PassTests(ServerTestCase):

    def test_the_pass_from_this_computer_works_and_no_other_does(self):
        server = self.start()
        status, body = server.call("GET", "/token", auth=False)
        self.assertEqual((status, body), (200, {"token": server.token}))
        for header in ("Bearer wrong", "bearer " + server.token, server.token, ""):
            status, _, _ = raw(server, "GET", "/folders", headers={"Authorization": header}, auth=False)
            self.assertEqual(status, 401, header)

    def test_a_new_server_has_a_new_pass(self):
        first = self.start()
        old = first.token
        first.kill()
        second = self.start()
        self.assertNotEqual(second.token, old)
        status, _, _ = raw(second, "GET", "/folders", headers={"Authorization": "Bearer " + old}, auth=False)
        self.assertEqual(status, 401)

    def test_only_this_computer_is_given_the_pass(self):
        sent = []
        handler = object.__new__(magpie_server.MagpieHandler)
        handler._send_json = lambda code, obj: sent.append((code, obj))
        for address in ("192.168.1.20", "10.0.0.1", "::1", "127.0.0.1"):
            handler.client_address = (address, 50000)
            handler._handle_token()
        self.assertEqual([code for code, _ in sent], [403, 403, 200, 200])
        self.assertEqual(sent[2][1], {"token": magpie_server.AUTH_TOKEN})


class OriginTests(ServerTestCase):
    """Only YouTube and the app's own window may read the server's answers in a browser."""

    def test_allowed_pages(self):
        server = self.start()
        for origin in ("https://www.youtube.com", "https://youtube.com", "tauri://localhost", "http://tauri.localhost",
                       "http://localhost:1420"):
            status, headers, _ = raw(server, "OPTIONS", "/jobs", headers={"Origin": origin}, auth=False)
            self.assertEqual(status, 204, origin)
            self.assertEqual(headers.get("access-control-allow-origin"), origin)
            self.assertEqual(headers.get("access-control-allow-headers"), "Content-Type, Authorization")
            status, headers, _ = raw(server, "GET", "/settings", headers={"Origin": origin})
            self.assertEqual((status, headers.get("access-control-allow-origin")), (200, origin))

    def test_any_other_page_is_not_told(self):
        server = self.start()
        for origin in ("https://evil.example", "https://www.youtube.com.evil.example", "null", "http://localhost:1421"):
            for method, path in (("OPTIONS", "/jobs"), ("GET", "/token"), ("GET", "/health")):
                _, headers, _ = raw(server, method, path, headers={"Origin": origin}, auth=False)
                self.assertNotIn("access-control-allow-origin", headers, (origin, path))


class UnusableRequestTests(ServerTestCase):

    def test_unknown_paths(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/nothing-here")[0], 404)
        self.assertEqual(server.call("POST", "/nothing-here", {}, auth=False)[0], 404)

    def test_jobs_lookups(self):
        server = self.start()
        self.assertEqual(server.call("GET", "/jobs?url=")[0], 400)
        self.assertEqual(server.call("GET", "/jobs")[0], 400)
        self.assertFalse(server.call("GET", "/settings")[1]["stash_buttons"])
        self.assertEqual(server.call("GET", "/jobs/no-such-job"), (404, {"error": "no such job"}))
        _, job = self.create(server, ZOO, "Known")
        self.assertEqual(server.call("GET", f"/jobs/{job['id']}/other")[0], 404)
        page = urllib.parse.quote(ZOO, safe="")
        self.assertEqual(server.call("GET", "/jobs?url=" + page, auth=False)[0], 401)
        self.assertFalse(server.call("GET", "/settings")[1]["stash_buttons"])

    def test_stash_requests_that_cant_be_queued(self):
        server = self.start()
        json_header = {"Content-Type": "application/json"}
        for body, error in ((b"", "empty body"), (b"{nope", "invalid JSON"),
                            (json.dumps({"url": "https://youtu.be/x", "format": "wav"}).encode(), "format must be mp3 or mp4"),
                            (json.dumps({"format": "mp3"}).encode(), "missing url"),
                            (json.dumps({"url": ""}).encode(), "missing url")):
            status, _, data = raw(server, "POST", "/jobs", body, json_header)
            self.assertEqual((status, json.loads(data)), (400, {"error": error}), body)
        self.assertEqual(server.call("GET", "/jobs/recent")[1]["jobs"], [])

    def test_library_actions_that_cant_run(self):
        server = self.start()
        apply = server.call("POST", "/library/sync/apply", {"action": "send", "ids": []})
        backup = server.call("POST", "/library/backup", {"path": ""})
        if magpie_library.AVAILABLE:
            self.assertEqual(apply[0], 400)
            self.assertEqual((backup[0], backup[1]["action"]), (400, "none"))
        else:
            self.assertEqual((apply[0], apply[1]["action"]), (503, "restart"))
            self.assertEqual((backup[0], backup[1]["action"]), (503, "none"))
        self.assertEqual(server.call("POST", "/library/backup", {"path": ""}, auth=False)[0], 401)

    @unittest.skipIf(sys.platform == "darwin", "on a Mac this opens the real folder picker")
    def test_no_folder_picker_off_a_mac(self):
        server = self.start()
        status, body = server.call("POST", "/choose-folder", {})
        self.assertEqual((status, body), (501, {"error": "Choose the folder in the Magpie app.", "action": "none"}))
