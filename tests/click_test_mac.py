"""The clean Mac the functional test runs on: a macOS virtual machine on this
Mac, run by Tart, so the test never touches the screen in use.

Everything lives under Magpie's cache folder (magpie_paths), in test-mac/:
Tart itself, and these virtual machines:

    magpie-base    the macOS image as downloaded; nothing is ever added to it
    magpie-run     a fresh copy of magpie-base for one run, deleted after it

make test-mac (run before every make test and make test-one) downloads Tart and
the image when they are missing, and deletes anything else in test-mac/. The
test itself (test_functional) copies, boots and deletes magpie-run; nothing
here waits for a person.
"""

import hashlib
import json
import os
import shutil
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
BASE, RUN = "magpie-base", "magpie-run"

HOME = magpie_paths.Dirs(env={}).cache / "test-mac"
TART = HOME / "tart.app" / "Contents" / "MacOS" / "tart"
TART_HOME = HOME / "machines"
APP_BUILT = ROOT / "desktop" / "src-tauri" / "target" / "release" / "bundle" / "macos" / "Magpie.app"
# What test-mac/ may hold; setup() deletes everything else.
KEPT = ("tart.app", "LICENSE", "tart.tar.gz", TART_HOME.name, f"{RUN}.log")

# Inside the test Mac. Tart shares a folder of this Mac at /Volumes/My Shared Files/<name>.
SHARED = "/Volumes/My Shared Files"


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


def tidy():
    """Delete every virtual machine and file in test-mac/ that this file doesn't name."""
    # The machines made here are the folders in vms/; `tart list` also lists
    # Tart's cached download of the image, which is not one of them.
    made = TART_HOME / "vms"
    for name in sorted(p.name for p in made.iterdir() if p.is_dir()) if made.is_dir() else []:
        if name in (BASE, RUN):
            continue
        tart("stop", name, check=False, timeout=120)
        tart("delete", name)
        say(f"deleted the virtual machine {name}, which nothing here names")
    for entry in sorted(HOME.iterdir()):
        if entry.name in KEPT:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
        say(f"deleted {entry}, which nothing here names")


class Machine:
    """A copy of source, booted with no window and sharing the built
    Magpie.app; stopped and deleted when the with block ends."""

    def __init__(self, name, source):
        self.name = name
        if name in machines():
            tart("stop", name, check=False)
            tart("delete", name)
        tart("clone", source, name)
        command = [str(TART), "run", name, "--no-graphics"]
        if APP_BUILT.is_dir():
            command.append(f"--dir=app:{APP_BUILT.parent}:ro")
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
                tart("delete", name, check=False)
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
                tart("delete", name, check=False)
                raise AssertionError(f"the test Mac {name} didn't start: {last}; log: {tail}")
            time.sleep(3)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()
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
                             f"/usr/bin/log show --last 20s --style compact --predicate "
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


def install_magpie(mac):
    """The Magpie.app built from this checkout, in the test Mac's Applications folder."""
    mac.sh(f"ditto '{SHARED}/app/Magpie.app' /Applications/Magpie.app")


def setup():
    """What the functional test needs before it runs: run by make test-mac."""
    install_tart()
    pull_base()
    tidy()
    say(f"ready: Tart {TART_VERSION}, {BASE}")


if __name__ == "__main__":
    try:
        setup()
    except AssertionError as exc:
        say(f"not ready: {exc}")
        sys.exit(1)
