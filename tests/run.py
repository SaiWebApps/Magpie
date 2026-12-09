#!/usr/bin/env python3
"""Magpie's test runner, supporting fast (offline), ui, live, full, and single-test runs.

Usage:
  tests/run.py                 # full suite (fast + ui + live)
  tests/run.py --suite fast    # offline Python unit & local-server tests (external network blocked)
  tests/run.py --suite ui      # Vitest UI tests + TypeScript type check
  tests/run.py --suite live    # real YouTube, iBroadcast, and clean-Mac VM tests
  tests/run.py <test_name>     # run one test, class, or module with minimal prerequisites
"""

import argparse
import io
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent / "desktop"
OFFLINE_GUARD = HERE / "offline_guard"
WORKERS = 10
FUNCTIONAL = "test_functional"

# Tests that require live external services (YouTube, iBroadcast, or the clean-Mac VM).
# Anything not matched here runs in `make test-fast` with outbound non-loopback sockets blocked.
LIVE_MODULES = {
    "test_functional",
    "test_youtube_userscript",
}
LIVE_CLASSES = {
    "test_computer_setup.DeviceLoginTests",
    "test_jobs.IBroadcastBackupTests",
    "test_library.EditorTests",
}
# Mixed classes where most methods are live; list the offline exceptions.
OFFLINE_EXCEPTIONS = {
    "test_jobs.JobQueueTests": {
        "test_connection_is_direct",
        "test_delete_from_ibroadcast_is_on_until_turned_off",
        "test_jobs_need_the_token",
        "test_stash_buttons_show_once_a_youtube_page_asks",
    },
}
LIVE_METHODS = {
    "test_ibroadcast_login.EnvironmentLoginTests.test_the_environment_alone_signs_in",
    "test_ibroadcast_login.EnvironmentLoginTests.test_live_wrong_expected_id_stops_before_music",
    "test_endpoints.LinkDetailsTests.test_a_youtube_music_song_carries_its_artist_and_album",
    "test_endpoints.LinkDetailsTests.test_a_plain_video_has_only_a_title",
    "test_endpoints.LinkDetailsTests.test_a_playlist_lists_its_videos_as_watch_links",
    "test_endpoints.LinkDetailsTests.test_a_link_youtube_refuses_has_no_details",
    "test_endpoints.StashPreviewTests.test_a_song_sent_to_ibroadcast_before",
    "test_endpoints.StashPreviewTests.test_both_places",
    "test_endpoints.StashPreviewTests.test_a_playlist_previews_each_file_and_checks_none",
    "test_folders.FolderTests.test_playlist_subfolder_adds_its_parent_once",
    "test_folders.FolderTests.test_mp3_stash_into_the_video_folder",
    "test_library.LibraryServerTests.test_stash_arrives_indexed_and_paired",
    "test_library.LibraryServerTests.test_stash_inside_a_library_folder_belongs_to_it",
    "test_library.LibraryServerTests.test_moving_into_a_new_folder_adds_it_to_the_list",
    "test_library.LibraryServerTests.test_activity_tracks_moves_and_deletes_and_undoes_them_newest_first",
}


def is_live(test_id):
    parts = test_id.split(".")
    mod = parts[0]
    cls = ".".join(parts[:2]) if len(parts) >= 2 else ""
    method = parts[2] if len(parts) >= 3 else ""
    if mod in LIVE_MODULES or cls in LIVE_CLASSES:
        return True
    if cls in OFFLINE_EXCEPTIONS:
        return method not in OFFLINE_EXCEPTIONS[cls]
    return test_id in LIVE_METHODS


def needs_ibroadcast_check(test_ids):
    """True if any selected test needs a verified iBroadcast login from the runner."""
    for tid in test_ids:
        mod = tid.split(".")[0]
        if mod in (FUNCTIONAL, "test_ibroadcast_login", "test_youtube_userscript"):
            continue
        if is_live(tid):
            return True
    return False


def enable_offline_guard():
    os.environ["MAGPIE_TEST_OFFLINE"] = "1"
    existing = os.environ.get("PYTHONPATH", "")
    guard = str(OFFLINE_GUARD)
    parts = [p for p in existing.split(os.pathsep) if p] if existing else []
    if guard not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([guard] + parts)
    if guard not in sys.path:
        sys.path.insert(0, guard)
    import sitecustomize  # noqa: F401


def prepare(verified_login=None, offline=False):
    os.environ["MAGPIE_TEST_REQUIRE_LIBRARY"] = "1"
    if offline:
        enable_offline_guard()
    for folder in (HERE.parent, HERE):       # Magpie's own modules, then the tests'
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    if verified_login is not None:
        import test_jobs
        test_jobs.verified_login.update(verified_login)


def tests_in(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from tests_in(test)
        else:
            yield test


def run_one(name):
    """One test (or one file), in a worker process: what a person reads, and its outcome."""
    out = io.StringIO()
    started = time.time()
    result = unittest.TextTestRunner(stream=out, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromName(name))
    failed = [test.id() for test, _ in result.failures + result.errors] + \
        [test.id() for test in result.unexpectedSuccesses]
    return {"id": name, "ran": result.testsRun, "failed": failed, "skipped": [(t.id(), r) for t, r in result.skipped],
            "text": out.getvalue(), "seconds": time.time() - started}


def start_front_end(report):
    return (subprocess.Popen(["npx", "vitest", "run", "--reporter=default", "--reporter=json", f"--outputFile={report}"],
                             cwd=DESKTOP, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True),
            subprocess.Popen(["npx", "tsc", "--noEmit"], cwd=DESKTOP,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))


def checked_login():
    """Return the verified credential to hand to workers after the trash check."""
    import ibroadcast_login
    import test_jobs
    try:
        token = test_jobs.ib_token()
    except ibroadcast_login.LoginError as exc:
        print(f"Tests not run. {exc}")
        return None
    theirs = test_jobs.not_test_songs_in_trash()
    if theirs:
        print(f"Tests not run: the test account's iBroadcast trash holds {len(theirs)} song(s) no test made, such as "
              f"“{theirs[0]}”. A test that deletes a song for good empties the whole trash. "
              "Restore those songs or empty the trash in iBroadcast, then run the tests again.")
        return None
    return token


def table(rows, results):
    print(f"\n{'PART':<14}" + "".join(f"{c:>12}" for c in ("RAN", "PASSED", "FAILED", "SKIPPED")) + "      RESULT")
    for part, *counts, ok in rows:
        print(f"{part:<14}" + "".join(f"{str(c):>12}" for c in counts) + ("      pass" if ok else "      FAIL"))
    for r in results:
        for name, reason in r["skipped"]:
            print(f"  skipped: {name} ({reason})")
    for r in results:
        for name in r["failed"]:
            print(f"  FAILED: {name}")


def server_row(part, results):
    ran = sum(r["ran"] for r in results)
    failed = sum(len(r["failed"]) for r in results)
    skipped = sum(len(r["skipped"]) for r in results)
    return (part, ran, max(0, ran - failed - skipped), failed, skipped, failed == 0 and ran > 0)


def run_pool(test_ids, token=None, offline=False):
    results = []
    if not test_ids:
        return results
    with multiprocessing.get_context("spawn").Pool(
        min(WORKERS, len(test_ids)), initializer=prepare, initargs=(token, offline)
    ) as pool:
        for outcome in pool.imap_unordered(run_one, test_ids):
            results.append(outcome)
            print(outcome["text"], end="", flush=True)
    return results


def run_ui_suite():
    started = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "vitest.json"
        vitest, tsc = start_front_end(report)
        vitest_text, _ = vitest.communicate()
        tsc_text, _ = tsc.communicate()
        print(vitest_text + tsc_text, end="")
        data = json.loads(report.read_text()) if report.is_file() else {}
    front_failed = data.get("numFailedTests", 0)
    rows = [
        ("Front end", data.get("numTotalTests", 0), data.get("numPassedTests", 0), front_failed,
         data.get("numPendingTests", 0) + data.get("numTodoTests", 0), vitest.returncode == 0 and front_failed == 0 and bool(data)),
        ("Type check", "-", "-", "-", "-", tsc.returncode == 0),
    ]
    table(rows, [])
    print(f"\ntotal: {time.time() - started:.1f} s")
    return 0 if all(row[-1] for row in rows) else 1


def run_fast_suite():
    started = time.time()
    all_tests = [t.id() for t in tests_in(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE)))]
    fast_ids = [tid for tid in all_tests if not is_live(tid)]
    results = run_pool(fast_ids, token=None, offline=True)
    rows = [server_row("Fast offline", results)]
    table(rows, results)
    slowest = sorted(results, key=lambda r: r["seconds"], reverse=True)[:3]
    if slowest:
        print("\nslowest: " + ", ".join(f"{r['id']} {r['seconds']:.1f} s" for r in slowest))
    print(f"total: {time.time() - started:.1f} s")
    return 0 if all(row[-1] for row in rows) else 1


def run_live_suite():
    started = time.time()
    token = checked_login()
    if not token:
        return 1
    all_tests = [t.id() for t in tests_in(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE)))]
    live_ids = [tid for tid in all_tests if is_live(tid)]
    results = run_pool(live_ids, token=token, offline=False)
    functional = [r for r in results if r["id"].split(".")[0] == FUNCTIONAL]
    server = [r for r in results if r["id"].split(".")[0] != FUNCTIONAL]
    rows = [
        server_row("Live server", server),
        server_row("Clean Mac", functional),
    ]
    table(rows, results)
    slowest = sorted(results, key=lambda r: r["seconds"], reverse=True)[:3]
    if slowest:
        print("\nslowest: " + ", ".join(f"{r['id']} {r['seconds']:.0f} s" for r in slowest))
    print(f"total: {time.time() - started:.0f} s")
    return 0 if all(row[-1] for row in rows) else 1


def one(name):
    started = time.time()
    loaded = list(tests_in(unittest.defaultTestLoader.loadTestsFromName(name)))
    test_ids = [t.id() for t in loaded]
    if needs_ibroadcast_check(test_ids) and not checked_login():
        return 1
    outcome = run_one(name)
    print(outcome["text"], end="")
    table([server_row(name, [outcome])], [outcome])
    print(f"\n{time.time() - started:.1f} s")
    return 0 if outcome["ran"] and not outcome["failed"] else 1


def main():
    started = time.time()
    token = checked_login()
    if not token:
        return 1
    all_tests = [t.id() for t in tests_in(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE)))]

    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "vitest.json"
        vitest, tsc = start_front_end(report)
        results = run_pool(all_tests, token=token, offline=False)
        vitest_text, _ = vitest.communicate()
        tsc_text, _ = tsc.communicate()
        print(vitest_text + tsc_text, end="")
        data = json.loads(report.read_text()) if report.is_file() else {}

    functional = [r for r in results if r["id"].split(".")[0] == FUNCTIONAL]
    fast = [r for r in results if not is_live(r["id"])]
    live_server = [r for r in results if is_live(r["id"]) and r["id"].split(".")[0] != FUNCTIONAL]
    front_failed = data.get("numFailedTests", 0)
    rows = [
        server_row("Fast offline", fast),
        server_row("Live server", live_server),
        server_row("Clean Mac", functional),
        ("Front end", data.get("numTotalTests", 0), data.get("numPassedTests", 0), front_failed,
         data.get("numPendingTests", 0) + data.get("numTodoTests", 0), vitest.returncode == 0 and front_failed == 0 and bool(data)),
        ("Type check", "-", "-", "-", "-", tsc.returncode == 0),
    ]
    table(rows, results)
    slowest = sorted(results, key=lambda r: r["seconds"], reverse=True)[:3]
    print("\nslowest: " + ", ".join(f"{r['id']} {r['seconds']:.0f} s" for r in slowest))
    print(f"total: {time.time() - started:.0f} s")
    return 0 if all(row[-1] for row in rows) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--suite", choices=("all", "fast", "ui", "live"), default=None)
    args, rest = parser.parse_known_args()
    prepare()
    if args.suite == "fast":
        sys.exit(run_fast_suite())
    if args.suite == "ui":
        sys.exit(run_ui_suite())
    if args.suite == "live":
        sys.exit(run_live_suite())
    if rest:
        sys.exit(one(rest[0]))
    sys.exit(main())
