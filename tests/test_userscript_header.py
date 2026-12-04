#!/usr/bin/env python3
"""magpie.user.js is the one userscript Magpie ships.

Tampermonkey tells scripts apart by @name and @namespace, so one script means
every install from Magpie is an update of the same Magpie, never a second one
beside it. Its header is read line by line between its // ==UserScript== and
// ==/UserScript== marks, as key and value.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def header(path):
    """[(key, value)] in the order the file gives them."""
    pairs, inside = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if words[:2] == ["//", "==UserScript=="]:
            inside = True
            continue
        if words[:2] == ["//", "==/UserScript=="]:
            return pairs
        if inside and len(words) >= 2 and words[0] == "//" and words[1].startswith("@"):
            pairs.append((words[1], " ".join(words[2:])))
    raise AssertionError(f"{path.name} has no complete ==UserScript== block")


def values(pairs, key):
    return [value for k, value in pairs if k == key]


class UserscriptHeaderTests(unittest.TestCase):

    def setUp(self):
        self.script = header(ROOT / "magpie.user.js")

    def test_magpie_ships_one_userscript(self):
        self.assertEqual(sorted(p.name for p in ROOT.iterdir() if p.name.endswith(".user.js")), ["magpie.user.js"])
        self.assertEqual((values(self.script, "@name"), values(self.script, "@namespace")),
                         (["Magpie"], ["com.magpie.stash"]))

    def test_it_runs_on_youtube_and_reaches_only_magpie(self):
        self.assertEqual(values(self.script, "@match"), ["https://www.youtube.com/*", "https://youtube.com/*"])
        self.assertEqual(values(self.script, "@grant"), ["GM_xmlhttpRequest"])
        self.assertEqual(values(self.script, "@connect"), ["127.0.0.1"])

    def test_it_loads_the_form_and_updates_itself_from_magpie(self):
        self.assertEqual(values(self.script, "@require"), ["http://127.0.0.1:7865/stash_form.js"])
        self.assertEqual(values(self.script, "@updateURL"), ["http://127.0.0.1:7865/magpie.user.js"])
        self.assertEqual(values(self.script, "@downloadURL"), ["http://127.0.0.1:7865/magpie.user.js"])
        version = values(self.script, "@version")
        self.assertEqual(len(version), 1)
        self.assertTrue(all(part.isdigit() for part in version[0].split(".")), version)


if __name__ == "__main__":
    unittest.main()
