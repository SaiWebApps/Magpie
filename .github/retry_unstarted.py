#!/usr/bin/env python3
"""Re-run the jobs of a finished tests run that GitHub never gave a machine.

GitHub sometimes cannot find a hosted runner for a job (macOS arm64 most
often) and cancels it without running a step, which fails the whole run
although no test ran. Those jobs, and only those, are run again:

  - a job that ran and failed is never re-run, so a real failure stays red;
  - a run whose branch has moved on is left alone: a newer push replaced it;
  - a run from a fork is left alone;
  - after MAX_ATTEMPTS attempts it stops.

Reads GITHUB_API_URL, GITHUB_REPOSITORY, GH_TOKEN, RUN_ID, RUN_ATTEMPT,
HEAD_SHA, HEAD_BRANCH and HEAD_REPO from the environment.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

MAX_ATTEMPTS = 3
FINE = ("success", "skipped", "neutral")


def never_started(job):
    """GitHub's record of a job no runner took: cancelled, no runner, no steps."""
    return job["conclusion"] == "cancelled" and not job["runner_id"] and not job["steps"]


def decide(run, jobs, branch_head):
    """(re-run or not, why)."""
    if run["run_attempt"] >= MAX_ATTEMPTS:
        return False, f"attempt {run['run_attempt']} was the last one allowed"
    if branch_head != run["head_sha"]:
        return False, "a newer commit on the branch replaced this run"
    unfinished = [job for job in jobs if job["conclusion"] not in FINE]
    if not unfinished:
        return False, "every job finished"
    ran = [job["name"] for job in unfinished if not never_started(job)]
    if ran:
        return False, "these jobs ran and did not pass, so the run stays failed: " + ", ".join(ran)
    return True, "GitHub never started: " + ", ".join(job["name"] for job in unfinished)


class GitHub:
    def __init__(self, api, repo, token):
        self.api, self.repo, self.token = api.rstrip("/"), repo, token

    def request(self, method, path, query=None):
        url = f"{self.api}/repos/{self.repo}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        with urllib.request.urlopen(req, timeout=30) as response:
            body = response.read()
        return json.loads(body) if body else None

    def jobs(self, run_id, attempt):
        found, page = [], 1
        while True:
            answer = self.request("GET", f"/actions/runs/{run_id}/attempts/{attempt}/jobs",
                                  {"per_page": 100, "page": page})
            found += answer["jobs"]
            if len(found) >= answer["total_count"] or not answer["jobs"]:
                return found
            page += 1

    def branch_head(self, branch):
        return self.request("GET", "/branches/" + urllib.parse.quote(branch, safe=""))["commit"]["sha"]

    def rerun_failed(self, run_id):
        self.request("POST", f"/actions/runs/{run_id}/rerun-failed-jobs")


def main(env=os.environ):
    repo = env["GITHUB_REPOSITORY"]
    if env["HEAD_REPO"] != repo:
        print("Left alone: the run is from a fork.")
        return 0
    github = GitHub(env.get("GITHUB_API_URL", "https://api.github.com"), repo, env["GH_TOKEN"])
    run_id = int(env["RUN_ID"])
    run = {"id": run_id, "run_attempt": int(env["RUN_ATTEMPT"]), "head_sha": env["HEAD_SHA"]}
    jobs = github.jobs(run_id, run["run_attempt"])
    rerun, why = decide(run, jobs, github.branch_head(env["HEAD_BRANCH"]))
    print(("Re-running. " if rerun else "Left alone: ") + why)
    if rerun:
        github.rerun_failed(run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
