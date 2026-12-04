#!/usr/bin/env python3
"""Magpie's buttons on YouTube, in the browser on this Mac that has them.

The browser is the one whose own settings show Tampermonkey installed. Each
test opens a real YouTube page in a new window of that browser, presses
Magpie's button there as a person would (through macOS Accessibility), fills
in the Stash form, and checks what lands on disk, in Magpie's library and in
iBroadcast. The window is closed afterwards, and every song made is deleted
with installed_magpie.forget. The tests run one after another, in the one window.

These use a video of their own (the app window tests stash "Me at the zoo"),
since a YouTube page shows the newest stash of its video, whoever made it.
"""

import json
import plistlib
import subprocess
import time
import unittest
import urllib.parse
from pathlib import Path

import accessibility
import installed_magpie
from test_jobs import SONG, ZOO, ZOO_TITLE, length, video_id

NAME = f"MagpieTest {installed_magpie.STAMP} YouTube"
PLAYLIST_SONG = f"MagpieTest {installed_magpie.STAMP} Playlist Song"
PLAYLIST_ALBUM = f"MagpieTest {installed_magpie.STAMP} Playlist"
TINY_LIST = "UU4QobU6STFB0P71PMvOGN5A"          # jawed's uploads: one video, "Me at the zoo"
VIDEO = f"https://www.youtube.com/watch?v={video_id(SONG)}"
PLAYLIST_PAGE = f"https://www.youtube.com/watch?v={video_id(ZOO)}&list={TINY_LIST}"
PLAYLIST_LINK = f"https://www.youtube.com/playlist?list={TINY_LIST}"

# Chromium browsers by where they keep their settings, and Tampermonkey's id
# in the Chrome and Edge stores.
BROWSERS = [("BraveSoftware/Brave-Browser", "Brave Browser"), ("Google/Chrome", "Google Chrome"),
            ("Microsoft Edge", "Microsoft Edge"), ("Vivaldi", "Vivaldi"), ("Chromium", "Chromium")]
TAMPERMONKEY = {"dhdgffkkebhmkfjojejmpbldmpobfkfo", "iikmkjmpaadaobahmlepeloendndfphd"}
NARROW_SPACE = " "


def browser_with_tampermonkey():
    support = Path.home() / "Library" / "Application Support"
    for folder, name in BROWSERS:
        app = Path("/Applications") / f"{name}.app"
        root = support / folder
        if not app.is_dir() or not root.is_dir():
            continue
        for profile in root.iterdir():
            for prefs in ("Secure Preferences", "Preferences"):
                path = profile / prefs
                if not path.is_file():
                    continue
                try:
                    settings = json.loads(path.read_text(encoding="utf-8")).get("extensions", {}).get("settings", {})
                except (OSError, ValueError):
                    continue
                if TAMPERMONKEY & set(settings):
                    return name, app
    raise AssertionError("No browser on this Mac has Tampermonkey, so Magpie's buttons can't be on YouTube")


def osascript(*lines):
    done = subprocess.run(["osascript", *[a for line in lines for a in ("-e", line)]], capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(f"the browser didn't do it: {done.stderr.strip()}")
    return done.stdout.strip()


def eventually(check, seconds=60, every=0.5, what="it"):
    deadline = time.time() + seconds
    while True:
        answer = check()
        if answer:
            return answer
        if time.time() > deadline:
            raise AssertionError(f"{what} didn't happen within {seconds}s")
        time.sleep(every)


def clock(seconds):
    """A time as the page writes it (toLocaleTimeString, hour and minute).
    Browsers put a narrow no-break space before AM/PM; older ones a space."""
    t = time.localtime(seconds)
    hm = f"{t.tm_hour % 12 or 12}:{t.tm_min:02d}"
    half = "AM" if t.tm_hour < 12 else "PM"
    return {f"{hm} {half}", f"{hm}{NARROW_SPACE}{half}"}


def same_page(address, url):
    """Whether a page's address is the video (and playlist) url names.
    YouTube adds to the address after a page loads (an index, a time)."""
    def key(link):
        parts = urllib.parse.urlsplit(link)
        query = urllib.parse.parse_qs(parts.query)
        return parts.netloc, parts.path, query.get("v"), query.get("list")
    return key(address) == key(url)


def describe(element):
    return f"{element.role}/{element.subrole} {element.texts()[:4]}"


class YouTubeButtonTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not accessibility.trusted():
            raise AssertionError("make test needs to control this Mac: allow the terminal in "
                                 "System Settings › Privacy & Security › Accessibility")
        from AppKit import NSRunningApplication
        cls.server = installed_magpie.Server()
        cls.folder = cls.server.songs_folder()
        cls.label = installed_magpie.magpie_server.folder_label(cls.folder)
        cls.name, path = browser_with_tampermonkey()
        cls.window_id = osascript(f'tell application "{cls.name}"', "set w to make new window",
                                  "return id of w", "end tell")
        ident = plistlib.loads((path / "Contents" / "Info.plist").read_bytes())["CFBundleIdentifier"]
        running = eventually(lambda: NSRunningApplication.runningApplicationsWithBundleIdentifier_(ident), 20,
                             what=f"{cls.name} opening")
        cls.browser = accessibility.app(running[0].processIdentifier())
        # A browser shows a page's contents to Accessibility once asked to.
        cls.browser.set("AXEnhancedUserInterface", True)
        cls.browser.set("AXManualAccessibility", True)

    @classmethod
    def tearDownClass(cls):
        try:
            osascript(f'tell application "{cls.name}" to close (first window whose id is {cls.window_id})')
        finally:
            songs = [s for n in (NAME, PLAYLIST_SONG) for s in cls.server.songs(n)]
            folders = [Path(s["path"]).parent for s in songs if Path(s["path"]).parent.name == PLAYLIST_ALBUM]
            installed_magpie.forget(cls.server, [NAME, PLAYLIST_SONG], files=folders)

    # ---- the page ----

    def open(self, url):
        self.url = url
        osascript(f'tell application "{self.name}" to set URL of active tab of '
                  f'(first window whose id is {self.window_id}) to "{url}"')
        eventually(self.page, 40, what=f"{url} loading")

    def page(self):
        """The page as it is now: YouTube keeps rebuilding it, so it's looked up fresh each time."""
        for area in self.browser.all(role="AXWebArea"):
            address = area.get("AXURL")
            if address is not None and same_page(str(address.absoluteString()), self.url):
                return area
        return None

    def find(self, **match):
        page = self.page()
        return page.first(**match) if page is not None else None

    def wait(self, seconds=30, **match):
        return eventually(lambda: self.find(**match), seconds, what=f"{match} showing on the page")

    def texts(self):
        page = self.page()
        return page.texts() if page is not None else []

    def field(self, label):
        return self.wait(role="AXTextField", label=label)

    # ---- Magpie's buttons and its form ----

    def to_front(self):
        """This test's window, in front of everything, as a person brings it forward to click in it."""
        osascript(f'tell application "{self.name}"', f"set index of (first window whose id is {self.window_id}) to 1",
                  "activate", "end tell")
        eventually(lambda: self.browser.get("AXFrontmost"), 10, what=f"{self.name} coming to the front")

    def open_form(self, text, link):
        """Click Magpie's button showing text, as a person does, until the
        Stash form opens with link. The userscript rebuilds its buttons when
        YouTube changes the page's address, so a click can land on one being
        replaced; a person would click again, and so does this, up to three times."""
        log_from = installed_magpie.APP_DIRS.log_file.stat().st_size
        pressed = []
        for _ in range(3):
            try:
                label = self.wait(40, role="AXStaticText", value=text)
            except AssertionError:
                raise AssertionError(f"{text!r} isn't on the page; it shows {self.texts()[:80]}; "
                                     f"the screen: {accessibility.snapshot('youtube')}") from None
            self.to_front()
            pressed.append(f"{describe(label.parent)} at {tuple(round(v) for v in label.frame())}")
            label.click()
            try:
                return eventually(lambda: (lambda f: f if f is not None and f.value == link else None)(
                    self.find(role="AXTextField", label="Link")), 6, what="the Stash form opening")
            except AssertionError:
                continue
        with open(installed_magpie.APP_DIRS.log_file, "rb") as log:
            log.seek(log_from)
            since = [line for line in log.read().decode("utf-8", "replace").splitlines()]
        page = self.page()
        fields = [(f.title, f.label, f.value[:60]) for f in page.all(role="AXTextField")] if page else []
        raise AssertionError(f"pressing Magpie's {text!r} button didn't open the Stash form.\n"
                             f"  pressed: {pressed}\n  text fields on the page: {fields}\n"
                             f"  the screen: {accessibility.snapshot('youtube')}\n  Magpie's server log since: {since[-20:]}")

    def fill(self, label, text):
        """Replace what a field in the Stash form says, as typing would."""
        self.field(label).set("AXValue", text)
        if self.field(label).value != text:
            field = self.field(label)
            field.focus()
            field.key("right", times=3)
            field.key("delete", times=len(field.value) + 2)
            field.type(text)
        eventually(lambda: self.field(label).value == text, 5, what=f"{label} saying {text!r}")

    def saved_message(self):
        backed = self.server.settings()["ibroadcast_upload"] and self.server.get("/ibroadcast")["account"] == "connected"
        return f"Saved to {self.label} · backed up to iBroadcast." if backed else f"Saved to {self.label}."

    # ---- the flows ----

    def test_0_the_browser_has_one_magpie_this_checkouts(self):
        import tampermonkey
        browser = tampermonkey.Browser()
        try:
            found = browser.magpies()
        finally:
            browser.close()
        name, version = tampermonkey.shipped()
        self.assertEqual(found, [(name, version, True)],
                         f"{self.name}'s Tampermonkey must have one Magpie, {name} {version}, switched on "
                         f"(make userscript puts it right); it has {found}")

    def test_1_stash_on_a_video_page_saves_the_song(self):
        youtube_title = self.server.call("POST", "/link/title", {"url": VIDEO})[1]["title"]
        self.open(VIDEO)
        self.open_form("Stash", VIDEO)
        eventually(lambda: self.field("Title").value == youtube_title, 30, what="the form showing YouTube's title")
        time.sleep(2)               # the rest of the details from YouTube
        self.fill("Title", NAME)
        self.wait(10, role="AXStaticText", value=f"{self.label}/{NAME}.mp3")
        self.wait(5, role="AXButton", title="Stash").press()

        self.wait(240, role="AXStaticText", value=self.saved_message())
        self.wait(10, role="AXStaticText", value="✅ Saved")
        path = self.folder / f"{NAME}.mp3"
        self.assertGreater(length(path), 60)
        self.assertEqual(self.server.song(NAME)["source_url"], VIDEO)
        if self.server.settings()["ibroadcast_upload"]:
            self.assertEqual(len(installed_magpie.ib_tracks(NAME)), 1)

    def test_2_the_page_remembers_the_stash_after_a_reload(self):
        found = self.server.get("/jobs?url=" + urllib.parse.quote(VIDEO, safe=""))["video"]
        self.assertIsNotNone(found, "Magpie has no stash of this video to show (test_1 makes it)")
        self.assertEqual(found["name"], NAME)
        self.open(VIDEO)
        shown = {f"At {t}: {self.saved_message()}" for t in clock(found["updated_at"])}
        eventually(lambda: shown & set(self.texts()), 30, what="the page showing the earlier stash")
        self.wait(10, role="AXStaticText", value="Stash")

    def test_3_stash_playlist_saves_each_song_into_the_album_folder(self):
        self.open(PLAYLIST_PAGE)
        self.open_form("Stash Playlist", PLAYLIST_LINK)
        title = self.wait(40, role="AXTextField", label="Title 1")
        self.assertEqual(title.value, ZOO_TITLE)
        time.sleep(1)
        self.fill("Album", PLAYLIST_ALBUM)
        self.fill("Title 1", PLAYLIST_SONG)
        self.wait(5, role="AXButton", title="Stash").press()
        self.wait(240, role="AXStaticText", value="✅ Saved")
        path = Path(self.server.song(PLAYLIST_SONG)["path"])
        self.assertTrue(path.is_file())
        self.assertAlmostEqual(length(path), 19, delta=3)


if __name__ == "__main__":
    unittest.main()
