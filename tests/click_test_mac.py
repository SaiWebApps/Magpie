"""The Mac the click tests run on: a macOS virtual machine on this Mac, run by
Tart, so the app-window and YouTube tests never touch the screen in use and
never cover each other's windows.

Click tests run only there. Until it is ready they fail, saying what is
missing; they never fall back to this Mac's screen and are never skipped.

Everything lives under Magpie's cache folder (magpie_paths), in test-mac/:
Tart itself, and these virtual machines:

    magpie-base    the macOS image as downloaded
    magpie-ready   magpie-base after every stage in STAGES: Python and Magpie's
                   test packages; Accessibility allowed for the tests; Brave
                   with Tampermonkey, and Magpie signed in to iBroadcast; a few
                   songs in Magpie's library. Allowing Accessibility, signing in
                   and adding Tampermonkey are done once by a person, in the
                   test Mac's window on this screen.
    magpie-prep    a copy of magpie-ready (or magpie-base) while stages are
                   added; it replaces magpie-ready once they all are done
    magpie-run     a fresh copy of magpie-ready for one run, deleted after it

Each run copies this checkout and the Magpie.app built from it
(desktop/src-tauri/target/…/Magpie.app) into magpie-run, opens Magpie there,
and runs the tests with tests/run.py inside it.
"""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import magpie_paths  # noqa: E402

TART_VERSION = "2.42.0"
TART_URL = f"https://github.com/openai/tart/releases/download/{TART_VERSION}/tart.tar.gz"
TART_BYTES = 22983178
TART_SHA256 = "a95dda214b5f676298430d665a8174992e6b300dd20c653385b60481ae819ddf"
IMAGE_REPO = "cirruslabs/macos-tahoe-base"
IMAGE_TAG = "latest"
IMAGE = f"ghcr.io/{IMAGE_REPO}:{IMAGE_TAG}"
BASE, PREP, READY, RUN = "magpie-base", "magpie-prep", "magpie-ready", "magpie-run"

HOME = magpie_paths.Dirs(env={}).cache / "test-mac"
TART = HOME / "tart.app" / "Contents" / "MacOS" / "tart"
TART_HOME = HOME / "machines"
READY_MARK = HOME / "magpie-ready-finished"
APP_BUILT = ROOT / "desktop" / "src-tauri" / "target" / "release" / "bundle" / "macos" / "Magpie.app"

# Inside the test Mac. Tart shares a folder of this Mac at /Volumes/My Shared Files/<name>.
SHARED = "/Volumes/My Shared Files"
G_HOME = "/Users/admin"
G_REPO = f"{G_HOME}/Magpie"
G_PYTHON = "/opt/homebrew/bin/python3.12"
G_VENV = f"{G_HOME}/magpie-venv"
G_VENV_PY = f"{G_VENV}/bin/python"
G_DATA = f"{G_HOME}/Library/Application Support/Magpie"
G_BRAVE = f"{G_HOME}/Library/Application Support/BraveSoftware/Brave-Browser"
COPY_LEAVES_OUT = ("node_modules", "target", "build", ".git", "floorplan", "__pycache__")
# Tampermonkey's ids in the Chrome Web Store and Edge's store, and its page in the first.
TAMPERMONKEY = ("dhdgffkkebhmkfjojejmpbldmpobfkfo", "iikmkjmpaadaobahmlepeloendndfphd")
TAMPERMONKEY_PAGE = "https://chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo"


def say(line):
    print(f"  test Mac: {line}", flush=True)


def _get_json(url, headers=None):
    request = urllib.request.Request(url, headers={"User-Agent": "magpie-tests", **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def image_bytes():
    """The macOS image's download size, read from its registry listing (nothing is downloaded)."""
    token = _get_json(f"https://ghcr.io/token?scope=repository:{IMAGE_REPO}:pull")["token"]
    manifest = _get_json(f"https://ghcr.io/v2/{IMAGE_REPO}/manifests/{IMAGE_TAG}", {
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.oci.image.manifest.v1+json"})
    return sum(layer.get("size", 0) for layer in manifest.get("layers", []))


def tart(*args, check=True, capture=True, timeout=None):
    done = subprocess.run([str(TART), *args], env={**os.environ, "TART_HOME": str(TART_HOME)},
                          capture_output=capture, text=True, timeout=timeout)
    if check and done.returncode:
        raise AssertionError(f"tart {' '.join(args)} failed: {(done.stderr or done.stdout or '').strip()[-400:]}")
    return done


def machines():
    return {m["Name"] for m in json.loads(tart("list", "--format", "json").stdout or "[]")}


# ---- setting it up, once ----

def install_tart():
    """Tart, checked against its published size and SHA-256 before it is unpacked."""
    if TART.is_file():
        return
    HOME.mkdir(parents=True, exist_ok=True)
    archive = HOME / "tart.tar.gz"
    say(f"downloading Tart {TART_VERSION} ({TART_BYTES:,} bytes)")
    digest = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(TART_URL, headers={"User-Agent": "magpie-tests"}),
                                timeout=60) as reply, open(archive, "wb") as out:
        while chunk := reply.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if archive.stat().st_size != TART_BYTES or digest.hexdigest() != TART_SHA256:
        archive.unlink()
        raise AssertionError("Tart's download didn't match its published size and SHA-256; it was deleted")
    with tarfile.open(archive) as tar:
        tar.extractall(HOME, filter="data")
    archive.unlink()
    if not TART.is_file():
        raise AssertionError(f"Tart's download held no {TART.relative_to(HOME)}")
    say(f"Tart {tart('--version').stdout.strip()} installed")


def pull_base():
    """The macOS image, kept as the virtual machine magpie-base."""
    if BASE in machines():
        return
    say(f"downloading the macOS image {IMAGE} ({image_bytes():,} bytes); this takes a while")
    started = time.time()
    tart("clone", IMAGE, BASE, capture=False)
    say(f"the macOS image is ready as {BASE} after {time.time() - started:.0f} s")


def stages_done():
    """The setup stages magpie-ready already has."""
    if READY not in machines() or not READY_MARK.is_file():
        return set()
    try:
        return set(json.loads(READY_MARK.read_text()))
    except ValueError:
        return {"packages", "accessibility"}     # a mark written before stages were recorded


def make_ready():
    """magpie-ready, with every stage in STAGES. Each missing stage is added on
    a copy, magpie-prep, which replaces magpie-ready as soon as that stage
    succeeds; if one fails, earlier completed stages are kept."""
    done = stages_done()
    missing = [s for s in STAGES if s not in done]
    if not missing:
        return
    if READY in machines() and not done:
        tart("delete", READY)       # left by a setup that never finished
    for stage in missing:
        source = READY if done else BASE
        say(f"preparing {PREP} from {source}: {stage}")
        if PREP in machines():
            tart("delete", PREP)
        tart("clone", source, PREP)
        try:
            STAGE_STEPS[stage]()
        except BaseException:
            tart("stop", PREP, check=False, timeout=120)
            tart("delete", PREP, check=False)
            raise
        if READY in machines():
            tart("delete", READY)
        tart("rename", PREP, READY)
        done.add(stage)
        READY_MARK.write_text(json.dumps([s for s in STAGES if s in done]) + "\n")


def add_packages():
    with Machine(PREP) as mac:
        python = mac.sh(f"test -x {G_PYTHON} || /opt/homebrew/bin/brew install --quiet python@3.12; "
                        f"{G_PYTHON} -V", timeout=1800).stdout.strip()
        mac.sh(f"rm -rf {G_VENV} && {G_PYTHON} -m venv {G_VENV}")
        mac.sh(f"{G_VENV_PY} -m pip install --disable-pip-version-check "
               f"-r '{SHARED}/magpie/requirements.txt'", timeout=1800)
        found = mac.sh(f"{G_VENV_PY} -c 'import ApplicationServices, beets'", check=False)
        if found.returncode:
            listed = mac.sh(f"{G_VENV_PY} -m pip list", check=False).stdout
            raise AssertionError(f"{python} on the test Mac installed requirements.txt, yet "
                                 f"{(found.stderr or '').strip()[-300:]}; its packages: {listed.strip()[-800:]}")
        say(f"{python} and Magpie's test packages are installed")


def add_tools():
    """The bundled download tools (yt-dlp, ffmpeg, ffprobe, deno) and Brave, installed once."""
    with Machine(PREP) as mac:
        copy_checkout(mac)
        mac.sh(f"cd {G_REPO} && {G_VENV_PY} magpie_tools.py install", timeout=900)
        mac.sh("test -d '/Applications/Brave Browser.app' || "
               "/opt/homebrew/bin/brew install --cask --quiet brave-browser", timeout=1800)
        say("yt-dlp, ffmpeg, ffprobe, deno and Brave are installed on the test Mac")


def wait_for_person(mac, done, minutes, what, status=None):
    deadline = time.time() + minutes * 60
    last_status = None
    while time.time() < deadline:
        if status is not None:
            current = status()
            if current != last_status:
                say(current)
                last_status = current
        if done():
            return
        time.sleep(3)
    raise AssertionError(f"{what} didn't happen on the test Mac within {minutes} minutes")


def add_accessibility():
    """Asks, in the test Mac's own window on this screen, for Accessibility for the tests."""
    say("ACTION NEEDED: the test Mac's window is opening on your screen. In it, allow the prompt "
        "for Accessibility (System Settings › Privacy & Security › Accessibility), once.")
    with Machine(PREP, window=True) as mac:
        ask = ("import ApplicationServices as A; "
               "print(A.AXIsProcessTrustedWithOptions({A.kAXTrustedCheckOptionPrompt: True}))")
        mac.sh(f"{G_VENV_PY} -c '{ask}'")
        check = f"{G_VENV_PY} -c 'import ApplicationServices as A; print(A.AXIsProcessTrusted())'"
        wait_for_person(mac, lambda: mac.sh(check, check=False).stdout.strip() == "True", 15,
                        "Allowing Accessibility")
        say("Accessibility is allowed on the test Mac")


def add_accounts():
    """Magpie on the test Mac, then, in its window on this screen, a person
    signs Magpie in to iBroadcast, installs Tampermonkey with user scripts
    allowed, and verifies the Stash buttons appear on YouTube."""
    say("ACTION NEEDED: the test Mac's window is opening on your screen. In it:\n"
        "    1. In Magpie: Settings › iBroadcast › Connect…, and sign in with the test iBroadcast account.\n"
        "    2. In Brave (make it the default browser if asked): add Tampermonkey, then open\n"
        "       brave://extensions/?id=dhdgffkkebhmkfjojejmpbldmpobfkfo and enable Allow User Scripts.\n"
        "    3. In Magpie: Settings › General › Set Up… › Add Buttons (in Brave) › Open YouTube and open any video.\n"
        "  The window closes automatically once iBroadcast, Tampermonkey, and the YouTube Stash buttons are all confirmed.")
    with Machine(PREP, window=True) as mac:
        install_magpie(mac)
        mac.open("/Applications/Magpie.app")
        mac.open("-a", "Brave Browser", TAMPERMONKEY_PAGE)
        prefs = f"'{G_BRAVE}/Default/Secure Preferences' '{G_BRAVE}/Default/Preferences'"
        ext_check = " || ".join(f"grep -qs {ident} {prefs}" for ident in TAMPERMONKEY)
        probe = (
            f"ib=$(test -s '{G_DATA}/ibroadcast-token.json' && echo 1 || echo 0); "
            f"tm=$( ( {ext_check} ) && echo 1 || echo 0 ); "
            f"yt=$(test -e '{G_DATA}/stash-buttons-seen' && echo 1 || echo 0); "
            f"echo \"$ib $tm $yt\""
        )
        state = {"ib": False, "tm": False, "yt": False}

        def check_all():
            parts = mac.sh(probe, check=False).stdout.strip().split()
            if len(parts) == 3:
                state["ib"], state["tm"], state["yt"] = (p == "1" for p in parts)
            return state["ib"] and state["tm"] and state["yt"]

        def describe_state():
            check_all()
            mark = lambda ok: "done" if ok else "waiting"
            return f"setup progress — iBroadcast: {mark(state['ib'])}, Tampermonkey: {mark(state['tm'])}, YouTube buttons: {mark(state['yt'])}"

        wait_for_person(mac, lambda: state["ib"] and state["tm"] and state["yt"], 20,
                        "Signing in to iBroadcast, adding Tampermonkey, and seeing YouTube buttons",
                        status=describe_state)
        mac.sh("osascript -e 'quit app \"Brave Browser\"'", check=False)
        mac.sh("osascript -e 'quit app \"Magpie\"'", check=False)
        time.sleep(2)
        say("Magpie is signed in to iBroadcast, Brave has Tampermonkey, and YouTube Stash buttons are verified on the test Mac")


def add_songs():
    """A few real songs in the test Mac's library, stashed by its own Magpie
    with iBroadcast upload off, so none reaches the iBroadcast library."""
    with Machine(PREP) as mac:
        copy_checkout(mac)
        install_magpie(mac)
        mac.open("-g", "/Applications/Magpie.app")
        done = mac.sh(f"cd {G_REPO}/tests && {G_VENV_PY} click_test_mac.py seed", check=False, timeout=1800)
        if done.returncode:
            raise AssertionError(f"stashing the test Mac's songs failed: "
                                 f"{(done.stderr or done.stdout or '').strip()[-600:]}")
        say((done.stdout or "").strip().splitlines()[-1])


def seed():
    """On the test Mac: stash SONGS through its own Magpie, upload off for them."""
    import installed_magpie
    server = installed_magpie.Server()
    deadline = time.time() + 120
    while True:
        try:
            before = server.settings()
            break
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(1)
    server.call("POST", "/settings", {"ibroadcast_upload": False})
    try:
        for url, name in SONGS:
            if server.songs(name):
                continue
            status, job = server.call("POST", "/jobs", {"url": url, "name": name, "format": "mp3"})
            if status not in (200, 201, 202):
                raise AssertionError(f"Magpie refused to stash {name}: {status} {job}")
            end = time.time() + 900
            while True:
                _, job = server.call("GET", f"/jobs/{job['id']}")
                if job["state"] in ("done", "failed"):
                    break
                if time.time() > end:
                    raise AssertionError(f"stashing {name} didn't finish in 15 minutes: {job}")
                time.sleep(1)
            if job["state"] != "done":
                raise AssertionError(f"stashing {name} failed: {job}")
            server.song(name)
    finally:
        server.call("POST", "/settings", {"ibroadcast_upload": before["ibroadcast_upload"]})
    print(f"the test Mac's library holds {', '.join(name for _, name in SONGS)}")


STAGES = ("packages", "accessibility", "tools", "accounts", "songs")
STAGE_STEPS = {"packages": add_packages, "accessibility": add_accessibility,
               "tools": add_tools, "accounts": add_accounts, "songs": add_songs}
SONGS = [("https://www.youtube.com/watch?v=jNQXAC9IVRw", "Me at the zoo"),
         ("https://www.youtube.com/watch?v=3BFTio5296w", "Test Mac Song"),
         ("https://www.youtube.com/watch?v=aqz-KE-bpKQ", "Big Buck Bunny")]


# ---- a running test Mac ----

class Machine:
    """A virtual machine running with no window (or with one, window=True),
    sharing this checkout and the built Magpie.app. With source, it is made
    as a copy of source first, and deleted afterwards if setting it up fails
    or it is magpie-run."""

    def __init__(self, name, source=None, window=False):
        self.name, self.made = name, False
        if source is not None:
            if name in machines():
                tart("stop", name, check=False)
                tart("delete", name)
            tart("clone", source, name)
            self.made = True
        command = [str(TART), "run", name, f"--dir=magpie:{ROOT}:ro"]
        if APP_BUILT.is_dir():
            command.append(f"--dir=app:{APP_BUILT.parent}:ro")
        if not window:
            command.append("--no-graphics")
        self.log_path = HOME / f"{name}.log"
        self.log_file = open(self.log_path, "w", encoding="utf-8")
        self.process = subprocess.Popen(command, env={**os.environ, "TART_HOME": str(TART_HOME)},
                                        stdout=self.log_file, stderr=subprocess.STDOUT)
        deadline = time.time() + 180
        last = ""
        while True:
            if self.process.poll() is not None:
                self.stop()
                tail = self.log_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
                raise AssertionError(f"the test Mac {name} exited early (code {self.process.returncode}): {tail}")
            try:
                done = tart("exec", name, "true", check=False, timeout=20)
                if done.returncode == 0:
                    break
                last = (done.stderr or "").strip()[-300:]
            except subprocess.TimeoutExpired:
                last = "it didn't answer within 20 s"
            if time.time() > deadline:
                self.stop()
                tail = self.log_path.read_text(encoding="utf-8", errors="replace").strip()[-400:]
                raise AssertionError(f"the test Mac {name} didn't start: {last}; log: {tail}")
            time.sleep(3)

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        self.stop()
        if self.made and (kind is not None or self.name == RUN):
            tart("delete", self.name, check=False)

    def sh(self, script, check=True, timeout=600, capture=True):
        done = tart("exec", self.name, "/bin/zsh", "-lc", script, check=False, capture=capture, timeout=timeout)
        if check and done.returncode:
            raise AssertionError(f"on the test Mac, `{script[:120]}` failed: "
                                 f"{(done.stderr or done.stdout or '').strip()[-500:]}")
        return done

    def open(self, *args):
        """macOS `open`, retried for a minute: just after the test Mac starts,
        its desktop session can refuse to launch apps for a while."""
        deadline = time.time() + 60
        while True:
            done = self.sh("open " + " ".join(f"'{a}'" if not a.startswith("-") else a for a in args), check=False)
            if done.returncode == 0:
                return
            err = (done.stderr or done.stdout or "").strip()
            if "Code=162" in err or time.time() > deadline:
                diag = ""
                if "Code=162" in err:
                    app = next((a for a in args if a.endswith(".app")), "")
                    check = (f"codesign --verify --deep --strict --verbose=2 '{app}' 2>&1; "
                             f"log show --last 20s --style compact --predicate "
                             f"'process == \"amfid\" OR process == \"syspolicyd\"' 2>&1 | tail -n 15")
                    diag = "\n  codesign/amfid: " + (self.sh(check, check=False).stdout or "").strip()[-800:]
                raise AssertionError(f"on the test Mac, `open {' '.join(args)}` failed: {err[-400:]}{diag}")
            time.sleep(3)

    def stop(self):
        tart("stop", self.name, check=False, timeout=120)
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(30)
        if getattr(self, "log_file", None) and not self.log_file.closed:
            self.log_file.close()


def copy_checkout(mac):
    leave_out = " ".join(f"--exclude={x}" for x in COPY_LEAVES_OUT)
    mac.sh(f"rsync -a --delete {leave_out} '{SHARED}/magpie/' {G_REPO}/")


def install_magpie(mac):
    """The Magpie.app built from this checkout, in the test Mac's Applications folder."""
    mac.sh("osascript -e 'quit app \"Magpie\"'", check=False)
    mac.sh(f"rm -rf /Applications/Magpie.app && ditto '{SHARED}/app/Magpie.app' /Applications/Magpie.app")


def setup():
    """Everything make test needs before the click tests can run: run by make test-mac."""
    install_tart()
    pull_base()
    if not APP_BUILT.is_dir():
        raise AssertionError(f"{APP_BUILT} isn't built")
    make_ready()
    say(f"ready: Tart {TART_VERSION}, {BASE}, {READY}")


def outcome(name):
    """Runs the click tests in name on a fresh copy of the test Mac, in run.py's shape."""
    started = time.time()
    try:
        if not TART.is_file():
            raise AssertionError("Tart isn't installed yet; make test sets it up first")
        missing = [s for s in STAGES if s not in stages_done()]
        if missing:
            raise AssertionError(f"the test Mac's setup isn't finished ({', '.join(missing)} still to do); "
                                 f"make test sets it up first")
        with Machine(RUN, source=READY) as mac:
            copy_checkout(mac)
            install_magpie(mac)
            tools_ok = " && ".join(f"test -x '{G_DATA}/bin/{tool}'" for tool in ("yt-dlp", "ffmpeg", "ffprobe", "deno"))
            mac.sh(f"( {tools_ok} ) || ( cd {G_REPO} && {G_VENV_PY} magpie_tools.py install )", timeout=900)
            mac.open("-g", "/Applications/Magpie.app")
            say(f"running {name} on a fresh VM…")
            limit = 300 if "." in name else 900
            mac.sh(f"rm -f /tmp/magpie-outcome.json && cd {G_REPO}/tests && "
                   f"MAGPIE_TEST_ON_TEST_MAC=1 {G_VENV_PY} run.py --json-file /tmp/magpie-outcome.json {name}",
                   check=False, capture=False, timeout=limit)
            raw = mac.sh("cat /tmp/magpie-outcome.json", check=False)
        try:
            result = json.loads((raw.stdout or "").strip())
        except ValueError:
            raise AssertionError(f"the tests on the test Mac gave no result: "
                                 f"{(raw.stderr or raw.stdout or '').strip()[-800:]}") from None
        # Output already streamed live above.
        result["text"] = ""
        result["seconds"] = time.time() - started
        return result
    except (AssertionError, OSError, subprocess.SubprocessError) as exc:
        return {"id": name, "ran": 0, "failed": [name], "skipped": [],
                "text": f"The click tests didn't run: {exc}\nNothing ran on this Mac's screen.\n",
                "seconds": time.time() - started}


if __name__ == "__main__":
    if sys.argv[1:] == ["seed"]:
        seed()
    else:
        try:
            setup()
        except AssertionError as exc:
            say(f"not ready: {exc}")
            sys.exit(1)
