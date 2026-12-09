#!/usr/bin/env python3
"""Magpie on a clean Mac: a fresh copy of the downloaded macOS image, booted
for this run and deleted after it. The test does every step itself: it boots
the Mac, installs the Magpie.app built from this checkout, opens it, checks
that no song or video is there, and stashes one song from YouTube with the
window's Stash button, as a person would. Nothing is signed in to.

It works Magpie's window through System Events, with macOS's own osascript."""

import base64
import hashlib
import json
import plistlib
import tempfile
import time
import unittest
from pathlib import Path

import click_test_mac as test_mac
import magpie_server
from test_jobs import ZOO, ZOO_TITLE

INSTALLED = "/Applications/Magpie.app"
# The kinds of thing the script runner lists in a window, longest names first.
KINDS = ("application process", "pop up button", "menu button", "static text", "scroll area", "radio group",
         "text field", "UI element", "menu item", "checkbox", "button", "window", "group", "image", "sheet",
         "table", "list", "menu", "row")


def reference(item):
    """One line of the script runner's listing, as the script runner takes it back:
    `button Stash of group 1 of window Magpie of application process magpie` becomes
    `button "Stash" of group 1 of window "Magpie"`."""
    parts = []
    for part in item.split(" of "):
        kind = next((k for k in KINDS if part.startswith(k + " ")), None)
        if kind is None:
            raise AssertionError(f"can't read {part!r} in {item!r}")
        if kind == "application process":
            continue
        rest = part[len(kind) + 1:]
        parts.append(f"{kind} {rest}" if rest.isdigit() else f'{kind} "{rest}"')
    return " of ".join(parts)


class FunctionalTests(unittest.TestCase):

    def test_1_magpie_on_a_clean_mac(self):
        self.assertTrue(test_mac.APP_BUILT.is_dir(), f"{test_mac.APP_BUILT} isn't built")
        info = plistlib.loads((test_mac.APP_BUILT / "Contents" / "Info.plist").read_bytes())
        program = f"Contents/MacOS/{info['CFBundleExecutable']}"
        built = hashlib.sha256((test_mac.APP_BUILT / program).read_bytes()).hexdigest()

        started = time.time()
        test_mac.say(f"copying {test_mac.BASE} to {test_mac.RUN} and booting it")
        with test_mac.Machine(test_mac.RUN, source=test_mac.BASE) as mac:
            version = mac.sh("sw_vers -productVersion").stdout.strip()
            test_mac.say(f"booted and answering after {time.time() - started:.0f} s: macOS {version}")
            self.assertTrue(version)

            self.assertNotEqual(mac.sh(f"test -e {INSTALLED}", check=False).returncode, 0,
                                "Magpie is already on the clean Mac")
            test_mac.say("Magpie isn't on it; installing the Magpie.app built from this checkout")
            test_mac.install_magpie(mac)
            installed = mac.sh(f"shasum -a 256 {INSTALLED}/{program}").stdout.split()[0]
            self.assertEqual(installed, built)
            test_mac.say(f"Magpie {info['CFBundleShortVersionString']} is installed after "
                         f"{time.time() - started:.0f} s; its program matches the built one")

            name = info["CFBundleExecutable"]
            health = f"curl -sf http://127.0.0.1:{magpie_server.LISTEN_PORT}/health"
            self.assertNotEqual(mac.sh(f"pgrep -x {name}", check=False).returncode, 0, "Magpie is already running")
            test_mac.say("Magpie isn't running; opening it")
            mac.open(INSTALLED)
            deadline = time.time() + 60
            while True:
                answer = mac.sh(health, check=False)
                if answer.returncode == 0:
                    break
                if time.time() > deadline:
                    seen = mac.sh(f"pgrep -lx {name}; tail -n 20 ~/Library/Logs/Magpie/magpie.log", check=False)
                    self.fail(f"Magpie's server didn't answer within 60 s of opening it; "
                              f"its process and log: {(seen.stdout + seen.stderr).strip()[-1200:]}")
                time.sleep(1)
            self.assertEqual(mac.sh(f"pgrep -x {name}", check=False).returncode, 0, "Magpie isn't running")
            test_mac.say(f"Magpie is open after {time.time() - started:.0f} s: its process is running "
                         f"and its server answers {answer.stdout.strip()[:200]}")

            def ask(path, token=None):
                header = f"-H 'Authorization: Bearer {token}' " if token else ""
                return json.loads(mac.sh(f"curl -sf {header}'http://127.0.0.1:{magpie_server.LISTEN_PORT}{path}'").stdout)

            token = ask("/token")["token"]
            folders = ask("/folders", token)["folders"]
            self.assertTrue(folders, "Magpie names no folders")
            for folder in folders:
                found = mac.sh(f"find '{folder['path']}' -type f ! -name '.*'", check=False)
                files = found.stdout.strip().splitlines()
                state = "holds no files" if found.returncode == 0 else "doesn't exist yet"
                test_mac.say(f"Magpie's folder {folder['path']} {state}")
                self.assertEqual(files, [], f"{folder['path']} already holds files")
            library = ask("/library", token)
            test_mac.say(f"Magpie's library lists {len(library['songs'])} songs; "
                         f"its counts: {json.dumps(library.get('counts'))}")
            self.assertEqual(library["songs"], [])

            magpie = f'(first process whose bundle identifier is "{info["CFBundleIdentifier"]}")'

            def screen():
                """A picture of the VM's screen, saved on this Mac."""
                mac.sh("screencapture -x /tmp/screen.png; "
                       "sips -s format jpeg -Z 1600 /tmp/screen.png --out /tmp/screen.jpg", check=False, timeout=30)
                picture = mac.sh("base64 -i /tmp/screen.jpg", check=False, timeout=30)
                if picture.returncode:
                    return f"(no picture: {(picture.stdout + picture.stderr).strip()[-200:]})"
                saved = Path(tempfile.gettempdir()) / "magpie-functional-screen.jpg"
                saved.write_bytes(base64.b64decode(picture.stdout))
                return str(saved)

            # The image lets osascript control System Events, yet not tart-guest-agent, which runs
            # these commands; macOS then asks on screen. This copies osascript's record for it.
            allow = ("create temp table one as select * from access where service='kTCCServiceAppleEvents' "
                     "and client='/usr/bin/osascript' and indirect_object_identifier='com.apple.systemevents'; "
                     "update one set csreq=null, client=(select client from access where "
                     "service='kTCCServiceAccessibility' and client like '%tart-guest-agent' limit 1); "
                     "insert or replace into access select * from one; select changes();")
            for records in ("$HOME/Library/Application Support/com.apple.TCC/TCC.db",
                            "/Library/Application Support/com.apple.TCC/TCC.db"):
                added = mac.sh(f'sudo -n sqlite3 "{records}" "{allow}"', check=False, timeout=30)
                self.assertEqual((added.returncode, added.stdout.strip()), (0, "1"),
                                 f"the record wasn't added to {records}: {added.stderr.strip()[-300:]}")

            def on_screen(line, seconds=10):
                """What macOS's own script runner reads from Magpie on screen, given up on after seconds."""
                return mac.sh(f"perl -e 'alarm {seconds}; exec @ARGV' osascript -e "
                              f"'tell application \"System Events\" to tell {magpie} to {line}'",
                              check=False, timeout=seconds + 20)

            deadline = time.time() + 30
            while True:
                windows = on_screen("get name of windows")
                if windows.returncode == 0 and "Magpie" in [w.strip() for w in windows.stdout.split(",")]:
                    break
                if time.time() > deadline:
                    self.fail(f"no window named Magpie could be read within 30 s; the script runner said "
                              f"(exit {windows.returncode}): {(windows.stdout + windows.stderr).strip()[-800:]}; "
                              f"the VM's screen: {screen()}")
                time.sleep(1)
            test_mac.say(f"Magpie's window is read after {time.time() - started:.0f} s; its windows: {windows.stdout.strip()}")
            def holds():
                """Everything in Magpie's window, as the script runner lists it."""
                return on_screen('get entire contents of window "Magpie"', seconds=20).stdout.strip().split(", ")

            def find(kind, label, inside=None):
                """How the script runner names the first kind called label (inside, if given), or None."""
                start = f"{kind} {label} of " + (f"{inside} of " if inside else "")
                for item in holds():
                    if item.startswith(start):
                        return reference(item)
                return None

            def evidence():
                log = mac.sh("grep -v -e 'GET /jobs/recent' -e 'GET /activity' ~/Library/Logs/Magpie/magpie.log | tail -n 60",
                             check=False)
                body = json.dumps({"url": ZOO})
                asked = mac.sh(f"curl -s -m 40 -w '\\n(HTTP %{{http_code}}, %{{time_total}} s)' -X POST "
                               f"-H 'Authorization: Bearer {token}' -H 'Content-Type: application/json' "
                               f"-d '{body}' 'http://127.0.0.1:{magpie_server.LISTEN_PORT}/link/title'",
                               check=False, timeout=60)
                tools = mac.sh("ls -l \"$HOME/Library/Application Support/Magpie/bin\"", check=False)
                return (f"the VM's screen: {screen()}\n"
                        f"  Magpie's server, asked for the link's title, answers: {(asked.stdout + asked.stderr).strip()[-600:]}\n"
                        f"  Magpie's download tools: {(tools.stdout + tools.stderr).strip()}\n"
                        f"  Magpie's log, without its routine polling:\n      "
                        + (log.stdout + log.stderr).strip().replace("\n", "\n      "))

            def wait_for(kind, label, seconds, inside=None):
                """The window lists nothing inside it the first time it is asked, so this asks until it does."""
                deadline = time.time() + seconds
                while True:
                    found = find(kind, label, inside)
                    if found:
                        return found
                    if time.time() > deadline:
                        self.fail(f"no {kind} named {label!r} in Magpie's window within {seconds} s; {evidence()}")
                    time.sleep(1)

            def do(line):
                done = on_screen(line)
                self.assertEqual(done.returncode, 0, f"`{line}` failed: {(done.stdout + done.stderr).strip()[-400:]}")
                return done.stdout.strip()

            plus = wait_for("button", "Stash", 20)
            test_mac.say(f"the window shows its Stash button after {time.time() - started:.0f} s; pressing it")
            do(f"click {plus}")
            link = wait_for("text field", "Link", 15, inside="group Stash")
            test_mac.say(f"the Stash form is open after {time.time() - started:.0f} s; typing the link {ZOO}")
            do(f"set focused of {link} to true")
            do(f'keystroke "{ZOO}"')
            deadline = time.time() + 10
            while do(f"get value of {link}") != ZOO:
                if time.time() > deadline:
                    self.fail(f"the Link field says {do(f'get value of {link}')!r}, not the link; {evidence()}")
                time.sleep(1)
            title = wait_for("text field", "Title", 10, inside="group 1 of group Stash")
            test_mac.say(f"the Link field holds the link after {time.time() - started:.0f} s; "
                         f"waiting for the title from YouTube")
            deadline = time.time() + 30
            while do(f"get value of {title}") != ZOO_TITLE:
                if time.time() > deadline:
                    self.fail(f"the Title field says {do(f'get value of {title}')!r}, not {ZOO_TITLE!r}, "
                              f"30 s after the link was typed; {evidence()}")
                time.sleep(1)
            test_mac.say(f"the form shows YouTube's title {ZOO_TITLE!r} after {time.time() - started:.0f} s")

            do(f"click {wait_for('button', 'Stash', 10, inside='group Stash')}")
            test_mac.say("pressed the form's Stash button; watching the stash")
            deadline = time.time() + 240
            last = None
            while True:
                songs = ask("/library", token)["songs"]
                if songs:
                    break
                jobs = json.dumps(ask("/jobs/recent", token))
                if jobs != last:
                    test_mac.say(f"after {time.time() - started:.0f} s Magpie's unfinished stashes are: {jobs[:400]}")
                    last = jobs
                if '"state": "failed"' in jobs:
                    self.fail(f"the stash failed: {jobs[:800]}; {evidence()}")
                if time.time() > deadline:
                    self.fail(f"no song reached Magpie's library within 240 s of pressing Stash; {evidence()}")
                time.sleep(1)
            self.assertEqual(len(songs), 1, songs)
            song = songs[0]
            test_mac.say(f"Magpie's library lists the song after {time.time() - started:.0f} s: "
                         f"{song['name']!r} at {song['path']}")
            self.assertEqual((song["name"], song["source_url"]), (ZOO_TITLE, ZOO))
            music = next(f["path"] for f in folders if f["audio_default"])
            files = mac.sh(f"find '{music}' -type f ! -name '.*'").stdout.strip().splitlines()
            self.assertEqual(files, [song["path"]])
            seconds = float(mac.sh("\"$HOME/Library/Application Support/Magpie/bin/ffprobe\" -v error "
                                   f"-show_entries format=duration -of csv=p=0 '{song['path']}'").stdout.strip())
            self.assertAlmostEqual(seconds, 19, delta=3)
            test_mac.say(f"the only file in {music} is {song['path']}, {seconds:.0f} s of audio")

            # Verify the stashed song card actually appears in Magpie's window.
            def wait_for_text(text, seconds=25):
                deadline = time.time() + seconds
                while True:
                    items = holds()
                    for item in items:
                        if item.startswith(f"static text {text} of "):
                            return reference(item)
                    if time.time() > deadline:
                        texts = [i for i in items if i.startswith("static text ")][:20]
                        self.fail(f"song card text {text!r} never appeared in Magpie's window within {seconds} s; "
                                  f"saw static texts: {texts}; {evidence()}")
                    time.sleep(1)

            wait_for_text(ZOO_TITLE, 25)
            test_mac.say(f"Magpie's window displays the saved song card {ZOO_TITLE!r}")

            # Add a second distinguishable song in the same folder, verify both appear,
            # cancel a deletion (both survive), delete the second (first stays), then Undo.
            second_name = "Magpie Second Song"
            second_path = f"{music}/{second_name}.mp3"
            mac.sh("\"$HOME/Library/Application Support/Magpie/bin/ffmpeg\" -y -v error "
                   f"-i '{song['path']}' -c copy -metadata title='{second_name}' '{second_path}'")
            deadline = time.time() + 30
            while len(ask("/library", token)["songs"]) < 2:
                if time.time() > deadline:
                    self.fail(f"second song never appeared in /library; {evidence()}")
                time.sleep(1)
            second_card = wait_for_text(second_name, 25)
            test_mac.say(f"both {ZOO_TITLE!r} and {second_name!r} are visible in Magpie's window")

            # Select the second song and press Cmd+Backspace -> Cancel keeps both songs.
            do("set frontmost to true")
            do(f"click {second_card}")
            do("key code 51 using command down")
            cancel_btn = wait_for("button", "Cancel", 15)
            do(f"click {cancel_btn}")
            time.sleep(1)
            self.assertEqual(len(ask("/library", token)["songs"]), 2, "Cancel deleted a song")
            self.assertEqual(len(mac.sh(f"find '{music}' -not -path '*/.*' -type f").stdout.strip().splitlines()), 2)
            test_mac.say("Cancel kept both songs on disk and in the library")

            # Press Cmd+Backspace again -> Delete removes only the second song.
            do("key code 51 using command down")
            delete_btn = wait_for("button", "Delete", 15)
            do(f"click {delete_btn}")
            deadline = time.time() + 25
            while True:
                remaining = ask("/library", token)["songs"]
                if len(remaining) == 1:
                    break
                if time.time() > deadline:
                    self.fail(f"expected 1 song after Delete, got {remaining}; {evidence()}")
                time.sleep(1)
            self.assertEqual(remaining[0]["name"], ZOO_TITLE, "Delete removed the wrong song")
            files_after_delete = mac.sh(f"find '{music}' -not -path '*/.*' -type f").stdout.strip().splitlines()
            self.assertEqual(files_after_delete, [song["path"]])
            test_mac.say(f"Delete removed only {second_name!r}; {ZOO_TITLE!r} stayed untouched")

            # Open Activity and click Undo -> second song and its file return.
            activity_btn = wait_for("button", "Activity", 15)
            do(f"click {activity_btn}")
            undo_btn = wait_for("button", "Undo", 15)
            do(f"click {undo_btn}")
            deadline = time.time() + 25
            while True:
                restored = ask("/library", token)["songs"]
                if len(restored) == 2:
                    break
                if time.time() > deadline:
                    self.fail(f"Undo did not restore {second_name!r} within 25 s; {evidence()}")
                time.sleep(1)
            restored_names = {s["name"] for s in restored}
            self.assertEqual(restored_names, {ZOO_TITLE, second_name})
            files_after_undo = sorted(mac.sh(f"find '{music}' -not -path '*/.*' -type f").stdout.strip().splitlines())
            self.assertEqual(files_after_undo, sorted([song["path"], second_path]))
            test_mac.say(f"Undo restored {second_name!r} and its file; both songs are back")
        self.assertNotIn(test_mac.RUN, test_mac.machines())
        test_mac.say(f"{test_mac.RUN} is deleted after {time.time() - started:.0f} s")


if __name__ == "__main__":
    unittest.main()
