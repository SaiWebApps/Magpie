"""Tests for Magpie's Manifest V3 browser extension (Chrome/Brave/Edge/Safari)."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"


class ExtensionManifestTests(unittest.TestCase):

    def test_manifest_is_valid_mv3_and_restricted_to_magpie_and_youtube(self):
        manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["host_permissions"], ["http://127.0.0.1:7865/*"])
        self.assertEqual(manifest["background"]["service_worker"], "background.js")
        self.assertTrue((EXT / "background.js").is_file())
        self.assertTrue((EXT / "gm_bridge.js").is_file())

        scripts = manifest["content_scripts"]
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0]["matches"], ["https://www.youtube.com/*", "https://youtube.com/*"])
        self.assertEqual(scripts[0]["js"], ["gm_bridge.js", "stash_form.js", "magpie.user.js"])
        self.assertEqual(scripts[0]["run_at"], "document_idle")

    def test_background_worker_rejects_non_magpie_origins(self):
        src = (EXT / "background.js").read_text(encoding="utf-8")
        self.assertIn('const ALLOWED_ORIGIN = "http://127.0.0.1:7865";', src)
        self.assertIn('!msg.url.startsWith(ALLOWED_ORIGIN + "/")', src)
