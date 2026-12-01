#!/usr/bin/env python3
"""The CI retry (.github/retry_unstarted.py), run against a stand-in GitHub API
that serves real job records saved from this repository's own runs:

  never-started.json  run 46478862709, attempt 1: GitHub found no macOS arm64
                      runner for one job and cancelled it before any step
  test-failed.json    run 44005102983: a test failed on Windows on Arm
  all-passed.json     run 46229900829: every job passed

The stand-in hands jobs out five per page, so paging is exercised too.
"""

import contextlib
import importlib.util
import io
import json
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "ci"
REPO = "SaiWebApps/Magpie"
TOKEN = "test-token"
PAGE = 5

spec = importlib.util.spec_from_file_location("retry_unstarted", ROOT / ".github" / "retry_unstarted.py")
retry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retry)


def record(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeGitHub:
    """Answers the three requests the retry makes and notes every request."""

    def __init__(self, jobs, branch_head):
        self.jobs, self.branch_head, self.requests = jobs, branch_head, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, body=None):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                parts = url.path.split("/")
                fake.requests.append(("GET", url.path, self.headers.get("Authorization")))
                if parts[:4] != ["", "repos", *REPO.split("/")]:
                    return self.answer(404, {"message": "Not Found"})
                rest = parts[4:]
                if len(rest) == 2 and rest[0] == "branches":
                    return self.answer(200, {"commit": {"sha": fake.branch_head}})
                if len(rest) == 6 and rest[:2] == ["actions", "runs"] and rest[3] == "attempts" and rest[5] == "jobs":
                    page = int(urllib.parse.parse_qs(url.query).get("page", ["1"])[0])
                    chunk = fake.jobs[(page - 1) * PAGE: page * PAGE]
                    return self.answer(200, {"total_count": len(fake.jobs), "jobs": chunk})
                return self.answer(404, {"message": "Not Found"})

            def do_POST(self):
                fake.requests.append(("POST", self.path, self.headers.get("Authorization")))
                self.answer(201)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def posts(self):
        return [path for method, path, _ in self.requests if method == "POST"]


class RetryTests(unittest.TestCase):

    def run_retry(self, saved, attempt=None, branch_head=None, head_repo=REPO, jobs=None):
        run = saved["run"]
        fake = FakeGitHub(jobs if jobs is not None else saved["jobs"],
                          branch_head if branch_head is not None else run["head_sha"])
        self.addCleanup(fake.close)
        env = {"GITHUB_API_URL": fake.url, "GITHUB_REPOSITORY": REPO, "GH_TOKEN": TOKEN,
               "RUN_ID": str(run["id"]), "RUN_ATTEMPT": str(attempt or run["run_attempt"]),
               "HEAD_SHA": run["head_sha"], "HEAD_BRANCH": run["head_branch"], "HEAD_REPO": head_repo}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(retry.main(env), 0)
        return fake, out.getvalue()

    def test_a_job_github_never_started_is_run_again(self):
        saved = record("never-started")
        fake, said = self.run_retry(saved)
        self.assertEqual(fake.posts(), [f"/repos/{REPO}/actions/runs/{saved['run']['id']}/rerun-failed-jobs"])
        self.assertEqual(said.strip(), "Re-running. GitHub never started: suite (macos-latest, Python 3.9)")
        pages = [path for method, path, _ in fake.requests if path.endswith("/jobs")]
        self.assertEqual(len(pages), 4)        # 18 jobs, five a page
        self.assertEqual({auth for _, _, auth in fake.requests}, {f"Bearer {TOKEN}"})

    def test_a_job_that_ran_and_failed_is_never_run_again(self):
        fake, said = self.run_retry(record("test-failed"))
        self.assertEqual(fake.posts(), [])
        self.assertEqual(said.strip(), "Left alone: these jobs ran and did not pass, so the run stays failed: "
                                       "suite (windows-11-arm, Python 3.11)")

    def test_a_real_failure_beside_an_unstarted_job_keeps_the_run_failed(self):
        unstarted = record("never-started")
        failed = [job for job in record("test-failed")["jobs"] if job["conclusion"] == "failure"]
        fake, said = self.run_retry(unstarted, jobs=unstarted["jobs"] + failed)
        self.assertEqual(fake.posts(), [])
        self.assertIn("suite (windows-11-arm, Python 3.11)", said)

    def test_a_run_a_newer_push_replaced_is_left_alone(self):
        fake, said = self.run_retry(record("never-started"), branch_head="0" * 40)
        self.assertEqual(fake.posts(), [])
        self.assertEqual(said.strip(), "Left alone: a newer commit on the branch replaced this run")

    def test_it_stops_after_the_last_attempt(self):
        fake, said = self.run_retry(record("never-started"), attempt=retry.MAX_ATTEMPTS)
        self.assertEqual(fake.posts(), [])
        self.assertIn(f"attempt {retry.MAX_ATTEMPTS} was the last one allowed", said)

    def test_a_run_where_every_job_passed_is_left_alone(self):
        fake, said = self.run_retry(record("all-passed"))
        self.assertEqual(fake.posts(), [])
        self.assertEqual(said.strip(), "Left alone: every job finished")

    def test_a_run_from_a_fork_asks_github_nothing(self):
        fake, said = self.run_retry(record("never-started"), head_repo="someone/Magpie")
        self.assertEqual(fake.requests, [])
        self.assertEqual(said.strip(), "Left alone: the run is from a fork.")


if __name__ == "__main__":
    unittest.main()
