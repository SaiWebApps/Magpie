#!/usr/bin/env python3
"""Magpie's userscript in the browser's Tampermonkey: exactly one, at this checkout's version.

Tampermonkey keeps its own copy of each script. Magpie ships one,
magpie.user.js, which Magpie's server hands out (as Settings › Buttons on
YouTube › Add Buttons does). make userscript installs or updates it through
Tampermonkey's install page, then deletes every other Magpie script the
dashboard lists. make test checks the result (test_youtube_buttons).
"""

import json
import plistlib
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import accessibility  # noqa: E402
import magpie_server  # noqa: E402

ROOT = HERE.parent
SCRIPT_URL = f"http://127.0.0.1:{magpie_server.LISTEN_PORT}/magpie.user.js"
NAMES = {"Magpie", "Magpie (from disk)"}

# Chromium browsers by where they keep their settings; Tampermonkey's id in the
# Chrome and Edge stores.
BROWSERS = [("BraveSoftware/Brave-Browser", "Brave Browser"), ("Google/Chrome", "Google Chrome"),
            ("Microsoft Edge", "Microsoft Edge"), ("Vivaldi", "Vivaldi"), ("Chromium", "Chromium")]
TAMPERMONKEY = ("dhdgffkkebhmkfjojejmpbldmpobfkfo", "iikmkjmpaadaobahmlepeloendndfphd")

# The dashboard draws its controls with icon-font characters: a switch on, a
# switch off, and the delete button.
ON, OFF, DELETE = "", "", ""
INSTALL_BUTTONS = ("Install", "Update", "Reinstall", "Downgrade")
ON, OFF, DELETE = chr(0xF205), chr(0xF204), chr(0xF2ED)


def header(path, key):
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        words = line.split(None, 2)
        if words[:2] == ["//", f"@{key}"] and len(words) == 3:
            return words[2].strip()
    return None


def shipped():
    """(name, version) of the script this checkout ships."""
    return header(ROOT / "magpie.user.js", "name"), header(ROOT / "magpie.user.js", "version")


def eventually(check, seconds=60, every=0.5, what="it"):
    deadline = time.time() + seconds
    while True:
        answer = check()
        if answer:
            return answer
        if time.time() > deadline:
            raise AssertionError(f"{what} didn't happen within {seconds}s")
        time.sleep(every)


def osascript(*lines):
    done = subprocess.run(["osascript", *[a for line in lines for a in ("-e", line)]], capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(f"the browser didn't do it: {done.stderr.strip()}")
    return done.stdout.strip()


def browser_with_tampermonkey():
    """(app name, app path, Tampermonkey's id) for the browser that has it."""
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
                for ident in TAMPERMONKEY:
                    if ident in settings:
                        return name, app, ident
    raise AssertionError("No browser on this Mac has Tampermonkey, so Magpie's buttons can't be on YouTube")


class Browser:
    """A window of its own in the browser with Tampermonkey, read and clicked
    through Accessibility; close() closes just that window."""

    def __init__(self):
        from AppKit import NSRunningApplication
        self.name, path, self.extension = browser_with_tampermonkey()
        self.window = osascript(f'tell application "{self.name}"', "set w to make new window",
                                "return id of w", "end tell")
        ident = plistlib.loads((path / "Contents" / "Info.plist").read_bytes())["CFBundleIdentifier"]
        running = eventually(lambda: NSRunningApplication.runningApplicationsWithBundleIdentifier_(ident), 20,
                             what=f"{self.name} opening")
        self.app = accessibility.app(running[0].processIdentifier())
        # A browser shows a page's contents to Accessibility once asked to.
        self.app.set("AXEnhancedUserInterface", True)
        self.app.set("AXManualAccessibility", True)

    def go(self, url):
        osascript(f'tell application "{self.name}" to set URL of active tab of '
                  f'(first window whose id is {self.window}) to "{url}"')

    def to_front(self):
        osascript(f'tell application "{self.name}"', f"set index of (first window whose id is {self.window}) to 1",
                  "activate", "end tell")
        eventually(lambda: self.app.get("AXFrontmost"), 10, what=f"{self.name} coming to the front")

    def pages(self):
        found = []
        for area in self.app.all(role="AXWebArea"):
            address = area.get("AXURL")
            if address is not None:
                found.append((str(address.absoluteString()), area))
        return found

    def extension_page(self, check):
        """A Tampermonkey page for which check(page) holds."""
        for address, area in self.pages():
            if urllib.parse.urlsplit(address).netloc == self.extension and check(area):
                return area
        return None

    def close(self):
        osascript(f'tell application "{self.name}" to close (first window whose id is {self.window})')

    # ---- Tampermonkey ----

    def dashboard(self):
        self.go(f"chrome-extension://{self.extension}/options.html#nav=dashboard")
        return eventually(lambda: self.extension_page(lambda a: rows(a) is not None), 30,
                          what="Tampermonkey's dashboard listing its scripts")

    def magpies(self):
        """[(name, version, on)] of the Magpie scripts Tampermonkey has."""
        return [(n, v, o) for n, v, o, _ in rows(self.dashboard()) if n in NAMES]

    def install(self):
        """Install (or update) the script Magpie's server hands out, through
        Tampermonkey's Utilities › Install from URL and its install page."""
        self.go(f"chrome-extension://{self.extension}/options.html#nav=utils")
        page = eventually(lambda: self.extension_page(lambda a: a.first(role="AXTextField") is not None), 30,
                          what="Tampermonkey's Utilities page showing")
        fields = [f for f in page.all(role="AXTextField")]
        buttons = [b.title for b in page.all(role="AXButton")]
        # Install from URL: the field beside the page's Install button.
        pair = next(((f, f.parent.first(role="AXButton", title="Install")) for f in fields
                     if f.parent is not None and f.parent.first(role="AXButton", title="Install") is not None), None)
        if pair is None:
            raise AssertionError(f"no Install from URL field: {len(fields)} text fields; buttons {buttons}; "
                                 f"the screen: {accessibility.snapshot('tampermonkey')}")
        field, install = pair
        self.to_front()
        field.click()
        field.type(SCRIPT_URL)
        eventually(lambda: field.value == SCRIPT_URL, 5, what="the address in Install from URL")
        install.press()

        def button():
            for _, area in self.pages():
                for title in INSTALL_BUTTONS:
                    found = area.first(role="AXButton", title=title)
                    if found is not None and area != page:
                        return found
            return None
        try:
            found = eventually(button, 30, what="Tampermonkey offering to install Magpie's script")
        except AssertionError:
            raise AssertionError(f"Tampermonkey offered no install; the pages show "
                                 f"{[(a, p.texts()[:30]) for a, p in self.pages()]}; the screen: "
                                 f"{accessibility.snapshot('tampermonkey')}") from None
        self.to_front()
        found.click()
        name, version = shipped()
        eventually(lambda: (name, version, True) in self.magpies(), 30, what=f"Tampermonkey listing {name} {version}")

    def delete_others(self):
        """Delete every Magpie script but one copy of this checkout's."""
        keep = shipped()
        while True:
            mine = [r for r in rows(self.dashboard()) if r[0] in NAMES]
            extra = [r for r in mine if (r[0], r[1]) != keep] + [r for r in mine if (r[0], r[1]) == keep][1:]
            if not extra:
                return
            self.to_front()
            trash = next(e for e in extra[0][3].walk() if e.role == "AXStaticText" and e.value == DELETE)
            trash.click()
            ok = eventually(lambda: next((b for b in self.app.all(role="AXButton") if b.title == "OK"), None), 10,
                            what="Tampermonkey asking to confirm the delete")
            ok.press()
            eventually(lambda: len([r for r in rows(self.dashboard()) if r[0] in NAMES]) < len(mine), 15,
                       what=f"{extra[0][0]} {extra[0][1]} leaving the dashboard")


def rows(page):
    """(name, version, on, row) for each script the dashboard lists, or None
    when the page isn't the dashboard's list. A row is the smallest part of
    the page holding one switch and one delete button."""
    found = []
    for switch in [e for e in page.walk() if e.role == "AXStaticText" and e.value in (ON, OFF)]:
        row = switch.parent
        while row is not None:
            switches = [t for t in row.texts() if t in (ON, OFF)]
            if len(switches) > 1:
                row = None
                break
            if DELETE in row.texts():
                break
            row = row.parent
        if row is None:
            continue
        texts = row.texts()
        after = texts[texts.index(switch.value) + 1:]
        if len(after) >= 2:
            found.append((after[0], after[1], switch.value == ON, row))
    return found or None


def main():
    browser = Browser()
    try:
        browser.install()
        browser.delete_others()
        now = browser.magpies()
        print("Tampermonkey's Magpie scripts: " + ", ".join(f"{n} {v} {'on' if o else 'off'}" for n, v, o in now))
        name, version = shipped()
        return 0 if now == [(name, version, True)] else 1
    finally:
        browser.close()


if __name__ == "__main__":
    sys.exit(main())
