#!/usr/bin/env python3
"""Every test Magpie has, in one run, ending with a table of what ran.

make test runs this; it exits non-zero when any part fails. The server tests
run WORKERS at a time, each in its own process. The app window tests and the
YouTube button tests run on the click tests' own Mac (click_test_mac), one
file after the other, beside everything else. The front end's tests and type
check run alongside.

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
# Each of these drives one shared window, so its tests run one after another.
ONE_AT_A_TIME = ("test_app", "test_youtube_buttons")


def prepare():
    os.environ["MAGPIE_TEST_REQUIRE_LIBRARY"] = "1"
    for folder in (HERE.parent, HERE):       # Magpie's own modules, then the tests'
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def units(ids):
    """The one-at-a-time files first, since they take longest, then every
    other test on its own."""
    shared = [module for module in ONE_AT_A_TIME if any(i.split(".")[0] == module for i in ids)]
    return shared + [i for i in ids if i.split(".")[0] not in ONE_AT_A_TIME]


class _Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            s.write(data)
            s.flush()
        return len(data)

    def flush(self):
        for s in self.streams:
            s.flush()


def run_one(name, stream=None):
    """One test (or one file), in a worker process: what a person reads, and its outcome.
    Click tests run on their own Mac (click_test_mac), never on this one's screen."""
    if name.split(".")[0] in ONE_AT_A_TIME and not os.environ.get("MAGPIE_TEST_ON_TEST_MAC"):
        import click_test_mac
        return click_test_mac.outcome(name)
    out = io.StringIO()
    target = _Tee(out, stream) if stream is not None else out
    started = time.time()
    result = unittest.TextTestRunner(stream=target, verbosity=2).run(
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
    import test_jobs
    test_jobs.ib_token()        # renewed here once, if it needs it
    os.environ["MAGPIE_TEST_LOGIN_READY"] = "1"     # so no worker ever renews it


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
    renew_login_once()
    outcome = run_one(name)
    print(outcome["text"], end="")
    table([server_row(name, [outcome])], [outcome])
    print(f"\n{time.time() - started:.0f} s")
    return 0 if outcome["ran"] and not outcome["failed"] else 1


def main():
    started = time.time()
    renew_login_once()
    ids = list(test_ids(unittest.defaultTestLoader.discover(str(HERE), top_level_dir=str(HERE))))

    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "vitest.json"
        vitest, tsc = start_front_end(report)
        results = []
        click = [u for u in units(ids) if u in ONE_AT_A_TIME]
        with multiprocessing.get_context("spawn").Pool(WORKERS, initializer=prepare) as pool:
            pending = pool.imap_unordered(run_one, [u for u in units(ids) if u not in ONE_AT_A_TIME])
            # The click test files share the one test Mac, so they run one after
            # the other, here, while the workers run everything else.
            for name in click:
                outcome = run_one(name)
                results.append(outcome)
                print(outcome["text"], end="", flush=True)
            for outcome in pending:
                results.append(outcome)
                print(outcome["text"], end="", flush=True)
        vitest_text, _ = vitest.communicate()
        tsc_text, _ = tsc.communicate()
        print(vitest_text + tsc_text, end="")
        data = json.loads(report.read_text()) if report.is_file() else {}

    ui = [r for r in results if r["id"] in ONE_AT_A_TIME]
    server = [r for r in results if r["id"] not in ONE_AT_A_TIME]
    front_failed = data.get("numFailedTests", 0)
    rows = [
        server_row("Server", server),
        *[server_row({"test_app": "App window", "test_youtube_buttons": "YouTube"}[r["id"]], [r]) for r in ui],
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
    if sys.argv[1:2] == ["--json"]:
        # On the test Mac (click_test_mac): one outcome, as the last line, for this Mac's run.py.
        print("\n" + json.dumps(run_one(sys.argv[2])))
        sys.exit(0)
    if sys.argv[1:2] == ["--json-file"]:
        # Streams unittest lines live to stdout while writing the JSON outcome for click_test_mac.
        outcome = run_one(sys.argv[3], stream=sys.stdout)
        Path(sys.argv[2]).write_text(json.dumps(outcome), encoding="utf-8")
        sys.exit(0)
    sys.exit(one(sys.argv[1]) if len(sys.argv) > 1 else main())
