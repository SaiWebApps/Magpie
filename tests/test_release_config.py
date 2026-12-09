"""Offline checks for macOS Hardened Runtime entitlements and release configuration."""

import json
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "desktop" / "src-tauri"


class ReleaseConfigTests(unittest.TestCase):

    def test_entitlements_plist_supports_hardened_runtime_pyinstaller(self):
        path = TAURI / "Entitlements.plist"
        self.assertTrue(path.is_file())
        data = plistlib.loads(path.read_bytes())
        for key in (
            "com.apple.security.cs.allow-unsigned-executable-memory",
            "com.apple.security.cs.disable-library-validation",
            "com.apple.security.network.client",
            "com.apple.security.network.server",
        ):
            self.assertIs(data.get(key), True, f"missing entitlement: {key}")

    def test_tauri_conf_enables_hardened_runtime_and_entitlements(self):
        conf = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
        macos = conf["bundle"]["macOS"]
        self.assertEqual(macos.get("entitlements"), "Entitlements.plist")
        self.assertIs(macos.get("hardenedRuntime"), True)
        self.assertIs(conf["bundle"].get("createUpdaterArtifacts"), True)
        updater = conf.get("plugins", {}).get("updater", {})
        self.assertTrue(updater.get("pubkey"))
        self.assertTrue(any("latest.json" in ep for ep in updater.get("endpoints", [])))

    @unittest.skipIf(sys.platform == "win32", "macOS release script")
    def test_release_script_has_valid_bash_syntax(self):
        for rel in ("scripts/release_macos.sh", "scripts/build_safari_extension.sh"):
            script = ROOT / rel
            self.assertTrue(script.is_file(), rel)
            proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_ci_workflow_covers_macos_linux_and_windows(self):
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for os_name in ("macos-latest", "ubuntu-latest", "windows-latest"):
            self.assertIn(os_name, ci)
        self.assertIn("tests/run.py --suite fast", ci)
