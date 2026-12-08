#!/usr/bin/env python3
"""Every test Magpie has, in one run, ending with a table of what ran.

make test runs this; it exits non-zero when any part fails. The tests run
WORKERS at a time, each in its own process; the functional test boots its own
clean Mac (click_test_mac). The front end's tests and type check run alongside.

make test-one TEST=<name> runs just that test, class or file.
"""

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
WORKERS = 10
# Magpie on a clean Mac, with no iBroadcast account: its own row in the table.
FUNCTIONAL = "test_functional"


def prepare():
    os.environ["MAGPIE_TEST_REQUIRE_LIBRARY"] = "1"
    for folder in (HERE.parent, HERE):       # Magpie's own modules, then the tests'
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))


def tests_in(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from tests_in(test)
        else:
            yield test


def runs_alone(test):
    return getattr(getattr(test, test._testMethodName, None), "runs_alone", False)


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


def renew_login_once():
    """Returns False, having said why, when there is no test login, or when the
    test account's iBroadcast trash holds songs no test made, which a test's
    delete for good would empty."""
    import ibroadcast_login
    import test_jobs
    try:
        test_jobs.ib_token()        # renewed here once, if it needs it
    except ibroadcast_login.LoginError as exc:
        print(f"Tests not run. {exc}")
        return False
    os.environ["MAGPIE_TEST_LOGIN_READY"] = "1"     # so no worker ever renews it
    theirs = test_jobs.not_test_songs_in_trash()
    if theirs:
        print(f"Tests not run: the test account's iBroadcast trash holds {len(theirs)} song(s) no test made, such as "
              f"“{theirs[0]}”. A test that deletes a song for good empties the whole trash. "
              "Restore those songs or empty the trash in iBroadcast, then run the tests again.")
    return not theirs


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


def one(name):
    started = time.time()
    if name.split(".")[0] != FUNCTIONAL and not renew_login_once():
        return 1
    outcome = run_one(name)
    print(outcome["text"], end="")
    table([server_row(name, [outcome])], [outcome])
    print(f"\n{time.time() - started:.0f} s")
    return 0 if outcome["ran"] and not outcome["failed"] else 1


def main():
    started = time.time()
    if not renew_login_once():
        return 1
    tests = list(tests_in(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE))))
    alone = [t.id() for t in tests if runs_alone(t)]
    side_by_side = [t.id() for t in tests if not runs_alone(t)]

    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "vitest.json"
        vitest, tsc = start_front_end(report)
        results = []
        with multiprocessing.get_context("spawn").Pool(WORKERS, initializer=prepare) as pool:
            for outcome in pool.imap_unordered(run_one, side_by_side):
                results.append(outcome)
                print(outcome["text"], end="", flush=True)
            for name in alone:
                outcome = pool.apply(run_one, (name,))
                results.append(outcome)
                print(outcome["text"], end="", flush=True)
        vitest_text, _ = vitest.communicate()
        tsc_text, _ = tsc.communicate()
        print(vitest_text + tsc_text, end="")
        data = json.loads(report.read_text()) if report.is_file() else {}

    functional = [r for r in results if r["id"].split(".")[0] == FUNCTIONAL]
    server = [r for r in results if r["id"].split(".")[0] != FUNCTIONAL]
    front_failed = data.get("numFailedTests", 0)
    rows = [
        server_row("Server", server),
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
    prepare()
    sys.exit(one(sys.argv[1]) if len(sys.argv) > 1 else main())
