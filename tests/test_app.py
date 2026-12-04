#!/usr/bin/env python3
"""The Magpie app on this Mac, used as a person uses it.

Every test drives the installed Magpie.app through macOS Accessibility: it
presses the app's buttons, types into its fields, and reads what its window
shows. The app runs its own server and library, and talks to YouTube and to
the iBroadcast account it is connected to.

The tests make one song of their own, stashed from YouTube with the "+"
button, and every change they make is to that song; at the end it is deleted,
with everything that leaves behind (see installed_magpie.forget). Settings a test changes
are put back. The tests run in order, one after another, because they share
the one window.
"""

import json
import subprocess
import time
import unittest
from pathlib import Path

import accessibility
import installed_magpie
import test_library
from test_jobs import ZOO, ZOO_TITLE, length, probe

NAME = f"MagpieTest {installed_magpie.STAMP} UI"
RENAMED = f"MagpieTest {installed_magpie.STAMP} UI Renamed"
ARTIST = test_library.ARTIST
ALBUM = f"MagpieTest {installed_magpie.STAMP} UI Album"


def tags(path):
    return {k.lower(): v for k, v in probe(path)["format"].get("tags", {}).items()}


def eventually(check, seconds=60, every=0.5, what="it"):
    """check()'s answer once it is truthy."""
    deadline = time.time() + seconds
    while True:
        answer = check()
        if answer:
            return answer
        if time.time() > deadline:
            raise AssertionError(f"{what} didn't happen within {seconds}s")
        time.sleep(every)


class AppTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not accessibility.trusted():
            raise AssertionError("make test needs to control this Mac: allow the terminal in "
                                 "System Settings › Privacy & Security › Accessibility")
        cls.server = installed_magpie.Server()
        cls.running = installed_magpie.running_app()
        cls.app = accessibility.app(cls.running.processIdentifier())
        cls.folder = cls.server.songs_folder()
        cls.window_was_open = cls.main_window() is not None
        cls.settings_before = cls.server.settings()
        cls.bring_to_front()

    @classmethod
    def tearDownClass(cls):
        changed = {k: v for k, v in cls.settings_before.items()
                   if k != "stash_buttons" and cls.server.settings().get(k) != v}
        if changed:
            cls.server.call("POST", "/settings", changed)
        window = cls.main_window()
        if window is not None:
            stacks = window.first(role="AXCheckBox", title="Album Stacks")
            if stacks is not None and stacks.value != cls.stacks_before:
                stacks.press()
            if not cls.window_was_open:
                accessibility.Element(window.get("AXCloseButton"), cls.app.pid).press()

    stacks_before = "0"

    # ---- finding things in the window ----

    @classmethod
    def main_window(cls):
        for child in cls.app.children:
            if child.role == "AXWindow" and child.title == "Magpie":
                return child
        return None

    def window(self):
        return eventually(self.main_window, 20, what="the library window opening")

    def library(self):
        return self.window().wait(role="AXList", label="Library", seconds=30)

    def records(self):
        return [r for r in self.library().children if r.role == "AXGroup"]

    def record(self, name):
        for r in self.records():
            texts = r.texts()
            if texts and texts[0] == name:
                return r
        return None

    def wait_record(self, name, seconds=60, backed_up=False):
        def ready():
            r = self.record(name)
            if r is None:
                return None
            if backed_up and r.first(label="In iBroadcast") is None:
                return None
            return r
        try:
            return eventually(ready, seconds, what=f"{name!r} showing{' as backed up' if backed_up else ''}")
        except AssertionError as failed:
            r = self.record(name)
            shown = [(e.role, e.title, e.label, e.value) for e in r.walk() if e.title or e.label or e.value] if r else None
            raise AssertionError(f"{failed}; the record shows {shown}") from None

    def labelled(self, element, text):
        """The first element inside that shows text: as its title, its label or its value."""
        for e in element.walk():
            if text in (e.title, e.label, e.value):
                return e
        return None

    def tearDown(self):
        if self._outcome.success:
            return
        print(f"\n  the screen when {self._testMethodName} failed: {accessibility.snapshot('app')}", end="")
        # Close whatever the failure left open (a dialog, a menu, an editor), so the next test starts clean.
        for _ in range(3):
            self.app.key("escape")
            time.sleep(0.3)

    def search(self, text):
        field = self.window().wait(role="AXTextField", label="Search")
        field.focus()
        field.key("escape")
        field.focus()
        field.type(text)
        eventually(lambda: field.value == text, 5, what=f"typing {text!r} into the search")
        return field

    def clear_search(self):
        field = self.window().wait(role="AXTextField", label="Search")
        field.focus()
        field.key("escape")
        eventually(lambda: field.value == "", 5, what="clearing the search")
        field.key("escape")

    def select(self, name):
        """Search for name, then pick its record with the arrow key, as a person can."""
        self.search(name)
        eventually(lambda: [r.texts()[0] for r in self.records()] == [name], 10, what=f"only {name!r} showing")
        stacks = self.window().wait(role="AXCheckBox", title="Album Stacks")
        stacks.focus()
        stacks.key("right")
        return eventually(lambda: self.record(name) if self.record(name).get("AXSelected") else None, 5,
                          what=f"{name!r} being selected")

    def notice(self, text, seconds=60):
        """The notice at the bottom of the window, once it says text."""
        return self.window().wait(role="AXStaticText", value=text, seconds=seconds).parent

    def button_in(self, element, title):
        found = element.first(role="AXButton", title=title)
        if found is None:
            raise AssertionError(f"no {title!r} button in {element.texts()}")
        return found

    def menu_bar_menu(self):
        """The menu under Magpie's menu bar icon, opened as a click opens it."""
        def icon():
            extras = self.app.get("AXExtrasMenuBar")
            items = accessibility.Element(extras, self.app.pid).children if extras is not None else []
            return items[0] if items else None
        item = eventually(icon, 10, what="Magpie's menu bar icon showing")

        def menu():
            for found in self.app.all(role="AXMenu"):
                if found.first(role="AXMenuItem", title="Quit Magpie") is not None:
                    return found
            return None
        for action in ("AXPress", "AXShowMenu"):
            if action not in item.actions():
                continue
            accessibility.AXUIElementPerformAction(item.ref, action)
            try:
                return item, eventually(menu, 3, what="the menu bar menu opening")
            except AssertionError:
                self.app.key("escape")
        raise AssertionError(f"the menu bar icon opened no menu; it offers {item.actions()}, holds "
                             f"{[(c.role, c.title) for c in item.walk()]}, and the app's menus are "
                             f"{[[i.title for i in m.children][:4] for m in self.app.all(role='AXMenu')]}")

    @classmethod
    def bring_to_front(cls):
        """Open Magpie again, as from the Dock or Finder: it shows its window, in front."""
        subprocess.run(["open", cls.running.bundleURL().path()], check=True)
        eventually(lambda: cls.app.get("AXFrontmost") and cls.main_window() is not None, 15,
                   what="Magpie coming to the front with its window")

    # ---- the flows ----

    def test_01_the_menu_bar_icon_opens_the_window(self):
        try:
            accessibility.Element(self.window().get("AXCloseButton"), self.app.pid).press()
            eventually(lambda: self.main_window() is None, 10, what="the window closing")
            icon, menu = self.menu_bar_menu()
            titles = [item.title for item in menu.children if item.role == "AXMenuItem"]
            for title in ("Open Magpie", "Settings…", "Quit Magpie"):
                self.assertIn(title, titles)
            menu.first(role="AXMenuItem", title="Open Magpie").press()
            eventually(self.main_window, 15, what="Open Magpie opening the window")
        finally:
            if self.main_window() is None:
                self.bring_to_front()
        stacks = self.window().wait(role="AXCheckBox", title="Album Stacks")
        type(self).stacks_before = stacks.value
        if stacks.value == "1":
            stacks.press()
            eventually(lambda: stacks.value == "0", 5, what="album stacks turning off")

    def test_02_the_window_shows_every_song(self):
        self.clear_search()
        names = sorted(s["name"] for s in self.server.get("/library")["songs"])
        shown = eventually(lambda: self.records() or None, 30, what="records showing")
        self.assertGreaterEqual(len(shown), len(names))
        print(f"\n  window: {len(shown)} records for {len(names)} songs in the library", end="")
        if names:
            sample = names[len(names) // 2]
            parts = sample.split("_")
            # A name shows with a line break allowed after each "_".
            lines = [text for i, part in enumerate(parts) for text in (part, "_" if i < len(parts) - 1 else "") if text]
            self.search(sample)
            eventually(lambda: any(r.texts()[:len(lines)] == lines for r in self.records()), 10,
                       what=f"{sample!r} showing")
            self.clear_search()

    def test_03_plus_stashes_a_song_from_youtube(self):
        self.clear_search()
        window = self.window()
        window.wait(role="AXButton", label="Stash").press()
        link = window.wait(role="AXTextField", label="Link")
        link.focus()
        link.type(ZOO)
        title = eventually(lambda: (lambda f: f if f is not None and f.value == ZOO_TITLE else None)(
            window.first(role="AXTextField", label="Title")), 30, what="the Stash form filling in the title from YouTube")
        time.sleep(2)               # the rest of the details from YouTube
        title = window.first(role="AXTextField", label="Title")
        title.focus()
        title.key("right", times=3)
        title.key("delete", times=len(title.value) + 2)
        title.type(NAME)
        eventually(lambda: window.first(role="AXTextField", label="Title").value == NAME, 5, what="the new title")
        place = f"{installed_magpie.magpie_server.folder_label(self.folder)}/{NAME}.mp3"
        window.wait(role="AXStaticText", value=place, seconds=10)
        sheet = window.wait(role="AXTextField", label="Link").parent
        self.addClassCleanup(installed_magpie.forget, self.server, [NAME, RENAMED])
        self.button_in(sheet, "Stash").press()
        window.wait(role="AXTextField", label="Link", gone=True, seconds=10)

        record = self.wait_record(NAME, seconds=240, backed_up=True)
        self.assertIn(str(self.folder), [e.title for e in record.all(role="AXPopUpButton")])
        path = self.folder / f"{NAME}.mp3"
        self.assertAlmostEqual(length(path), 19, delta=3)
        self.assertEqual((tags(path).get("title"), tags(path).get("comment")), (NAME, ZOO))
        song = self.server.song(NAME)
        self.assertEqual((song["pair_state"], song["source_url"]), ("paired", ZOO))
        self.assertEqual(installed_magpie.ib_tracks(NAME), [song["ib_track_id"]])

    def test_04_search_and_the_songs_filter(self):
        self.search(NAME)
        eventually(lambda: [r.texts()[0] for r in self.records()] == [NAME], 10, what=f"only {NAME!r} showing")
        self.search(f"{NAME} nothing else")
        eventually(lambda: self.window().first(role="AXList", label="Library") is None or not self.records(), 10,
                   what="no records showing")
        self.clear_search()
        field = self.window().wait(role="AXTextField", label="Search")
        field.focus()
        counts = self.server.get("/library")["counts"]
        # A button's words are its title: the label, then the count.
        names = {f"Songs {counts['songs']:,}", f"Songs{counts['songs']:,}", "Songs"}
        try:
            songs = eventually(lambda: next((b for b in self.window().all(role="AXButton") if b.title in names), None),
                               10, what="the Songs filter in the search panel")
        except AssertionError:
            raise AssertionError(f"no Songs filter among the buttons {[b.title for b in self.window().all(role='AXButton')]}") from None
        songs.press()
        eventually(lambda: len(self.records()) == counts["songs"], 15, what=f"{counts['songs']} songs showing")
        remove = self.window().wait(role="AXButton", title="Remove")
        remove.press()
        self.clear_search()

    def test_05_album_stacks_turn_on_and_off(self):
        stacks = self.window().wait(role="AXCheckBox", title="Album Stacks")
        before = len(self.records())
        stacks.press()
        eventually(lambda: stacks.value == "1", 5, what="album stacks turning on")
        eventually(lambda: len(self.records()) < before, 15, what="albums gathering into stacks")
        stacks.press()
        eventually(lambda: stacks.value == "0" and len(self.records()) == before, 15, what="album stacks turning off")

    def test_06_typing_on_a_record_edits_it_and_undo_puts_it_back(self):
        self.select(NAME)
        record = self.record(NAME)
        record.type(RENAMED[:1])
        time.sleep(0.6)
        field = self.window().wait(role="AXTextField", label="Title")
        field.type(RENAMED[1:])
        eventually(lambda: field.value == RENAMED, 5, what="the new title")
        field.key("tab")
        artist = self.window().wait(role="AXComboBox", label="Artist") if self.window().first(role="AXComboBox", label="Artist") \
            else self.window().wait(role="AXTextField", label="Artist")
        artist.type(ARTIST)
        artist.key("tab")
        album = self.window().first(role="AXComboBox", label="Album") or self.window().wait(role="AXTextField", label="Album")
        album.type(ALBUM)
        album.key("return")
        self.notice("Saved", seconds=90)
        path = self.folder / f"{RENAMED}.mp3"
        eventually(path.is_file, 30, what=f"{path.name} on disk")
        self.assertFalse((self.folder / f"{NAME}.mp3").exists())
        self.assertEqual((tags(path)["title"], tags(path)["artist"], tags(path)["album"]), (RENAMED, ARTIST, ALBUM))
        song = self.server.song(RENAMED)
        remote = test_library.remote(song["ib_track_id"])
        self.assertEqual((remote["title"], remote["artist"], remote["album"]), (RENAMED, ARTIST, ALBUM))
        self.wait_record(RENAMED, seconds=30)

        self.window().key("z", command=True)            # ⌘Z
        original = self.folder / f"{NAME}.mp3"
        eventually(original.is_file, 60, what=f"{original.name} back on disk")
        self.assertFalse(path.exists())
        self.assertEqual(tags(original)["title"], NAME)
        eventually(lambda: test_library.remote(song["ib_track_id"])["title"] == NAME, 30, every=2,
                   what="iBroadcast taking the old title back")
        self.clear_search()
        self.wait_record(NAME, seconds=30)

    def test_07_moving_a_song_and_undo_in_the_activity_list(self):
        other = next((Path(f["path"]) for f in self.server.folders() if f["exists"] and Path(f["path"]) != self.folder), None)
        self.assertIsNotNone(other, "moving needs a second folder in Settings › Library")
        self.search(NAME)
        record = self.wait_record(NAME, 10)
        where = next(b for b in record.all(role="AXPopUpButton") if b.label != "YouTube")
        where.press()
        self.window().wait(role="AXMenuItem", title=str(other), seconds=5).press()
        moved = other / f"{NAME}.mp3"
        eventually(moved.is_file, 60, what=f"{NAME} moving to {other}")
        self.assertFalse((self.folder / f"{NAME}.mp3").exists())
        self.assertEqual(self.server.song(NAME)["path"], str(moved))

        self.window().wait(role="AXButton", title="Activity").press()
        popover = self.window().wait(role="AXGroup", label="Activity", seconds=5)
        rows = [row for row in popover.children if row.texts()[:1] == [NAME]]
        self.assertTrue(rows, popover.texts())
        self.button_in(rows[0], "Undo").press()
        eventually((self.folder / f"{NAME}.mp3").is_file, 60, what=f"{NAME} moving back")
        self.assertFalse(moved.exists())
        self.window().key("escape")
        self.clear_search()

    def test_08_copy_the_youtube_link(self):
        from AppKit import NSPasteboard, NSPasteboardTypeString
        board = NSPasteboard.generalPasteboard()
        saved = board.stringForType_(NSPasteboardTypeString)
        try:
            self.search(NAME)
            record = self.wait_record(NAME, 10)
            record.first(role="AXPopUpButton", label="YouTube").press()
            self.window().wait(role="AXMenuItem", title="Copy Link", seconds=5).press()
            eventually(lambda: board.stringForType_(NSPasteboardTypeString) == ZOO, 5, what="the link on the clipboard")
        finally:
            board.clearContents()
            if saved is not None:
                board.setString_forType_(saved, NSPasteboardTypeString)
            self.clear_search()

    def settings_window(self):
        def found():
            for child in self.app.children:
                if child.role == "AXWindow" and child.title in ("General", "Library", "iBroadcast"):
                    return child
            return None
        return eventually(found, 20, what="the Settings window opening")

    def test_09_settings_shows_and_changes_what_the_app_uses(self):
        settings = self.server.settings()
        ib = self.server.get("/ibroadcast")
        self.window().wait(role="AXButton", title="Settings").press()
        window = self.settings_window()
        try:
            def tab(name):
                window.wait(role="AXRadioButton", title=name, seconds=10).press()
                eventually(lambda: window.title == name, 10, what=f"the {name} tab")

            tab("General")
            window.wait(role="AXStaticText", value="Installed" if settings["stash_buttons"] else "Set Up…", seconds=10)
            login = window.wait(role="AXCheckBox", title="Open at Login")
            agent = Path.home() / "Library" / "LaunchAgents" / "Magpie.plist"
            self.assertEqual(login.value, "1" if agent.exists() else "0")

            tab("Library")
            for folder in self.server.folders():
                if folder["audio_default"] or folder["video_default"]:
                    window.wait(role="AXPopUpButton", label=folder["name"], seconds=10)
            switch = window.wait(role="AXCheckBox", title="Put each album in its own folder")
            self.assertEqual(switch.value, "1" if settings["album_folders"] else "0")
            switch.press()
            eventually(lambda: self.server.settings()["album_folders"] != settings["album_folders"], 10,
                       what="the server taking the new setting")
            switch.press()
            eventually(lambda: self.server.settings()["album_folders"] == settings["album_folders"], 10,
                       what="the setting going back")

            tab("iBroadcast")
            if ib["account"] == "connected":
                window.wait(role="AXStaticText", value="Connected", seconds=10)
                upload = window.wait(role="AXCheckBox", title="Upload new songs")
                self.assertEqual(upload.value, "1" if settings["ibroadcast_upload"] else "0")
                when = "keep" if not settings["ibroadcast_delete"] else settings["ibroadcast_delete_when"]
                label = {"keep": "Keep it on iBroadcast", "trash": "Move it to iBroadcast's trash",
                         "later": "Delete it from iBroadcast after 30 days",
                         "now": "Delete it from iBroadcast right away"}[when]
                eventually(lambda: self.labelled(window, label), 10, what=f"Settings showing {label!r}")
        finally:
            accessibility.Element(window.get("AXCloseButton"), self.app.pid).press()
            eventually(lambda: all(c.title not in ("General", "Library", "iBroadcast") for c in self.app.children), 10,
                       what="Settings closing")

    def test_10_delete_asks_first_and_undo_puts_it_back(self):
        path = self.folder / f"{NAME}.mp3"
        track = self.server.song(NAME)["ib_track_id"]
        settings = self.server.settings()
        record = self.select(NAME)
        record.key("delete", command=True)
        self.window().wait(role="AXStaticText", value=f"Delete “{NAME}”?", seconds=10)
        self.window().wait(role="AXButton", title="Delete", seconds=5).press()
        notice = self.notice("Deleted")
        self.assertFalse(path.exists())
        self.assertEqual(len(installed_magpie.held_copies(self.server, path.name)), 1)
        notice.first(role="AXButton", title="Undo").press()      # the notice stays 6 s
        self.notice("Put Back")
        eventually(path.is_file, 30, what=f"{path.name} coming back")
        self.wait_record(NAME, seconds=240, backed_up=True)
        self.assertEqual(len(installed_magpie.ib_tracks(NAME)), 1)
        self.clear_search()

    def test_11_holding_a_record_deletes_it(self):
        path = self.folder / f"{NAME}.mp3"
        self.bring_to_front()
        try:
            record = self.select(NAME)
            record.first(role="AXStaticText", value=NAME).hold(2.2)
            eventually(lambda: not path.exists(), 30, what=f"{path.name} leaving its folder")
            self.notice("Deleted")
            eventually(lambda: self.server.songs(NAME) == [], 15, what="the library dropping it")
            self.assertEqual(len(installed_magpie.held_copies(self.server, path.name)), 1)
            settings = self.server.settings()
            if settings["ibroadcast_delete"] and settings["ibroadcast_delete_when"] == "now":
                eventually(lambda: installed_magpie.ib_tracks(NAME) == [], 30, every=3, what="iBroadcast deleting the track")
        finally:
            self.clear_search()

    def test_12_closing_the_window_leaves_magpie_in_the_menu_bar(self):
        self.bring_to_front()
        bar = accessibility.Element(self.app.get("AXMenuBar"), self.app.pid)
        app_menu = next(item for item in bar.children if item.title == "Magpie")
        app_menu.press()
        app_menu.wait(role="AXMenuItem", title="Close Window", seconds=5).press()
        eventually(lambda: self.main_window() is None, 10, what="the window closing")
        eventually(lambda: accessibility.refreshed(self.running).activationPolicy() == 1, 10, what="the Dock icon going")
        self.assertEqual(self.server.call("GET", "/health")[0], 200)
        icon, menu = self.menu_bar_menu()
        menu.first(role="AXMenuItem", title="Open Magpie").press()
        self.window()
        eventually(lambda: accessibility.refreshed(self.running).activationPolicy() == 0, 10, what="the Dock icon coming back")


if __name__ == "__main__":
    unittest.main()
