---
name: project_test-approvals
description: Standing approvals for Magpie's tests — YouTube domains allowlisted for the real-download test, GitHub Actions CI on three OSes
metadata:
  type: project
---

- The real-download test runs from the Claude shell: `MAGPIE_TEST_REAL=1 python3 -m unittest tests.test_jobs.RealDownloadTest -v`. The user approved `www.youtube.com` and `googlevideo.com` in `~/.claude-work/apple/dangerous_allowed_domains.csv` (2026-11-15) and chose to keep them. Don't ask to add them again; a new blocked host still needs its own approval.
- GitHub Actions in SaiWebApps/Magpie runs the tests on Windows, Linux and macOS (approved 2026-11-15). The user has no Windows PC, so Windows proof comes from CI only.

**Why:** these were decided once; asking again wastes the user's time.

**How to apply:** use the real-download test and CI freely. Related: [[feedback_never-shrink-allowlist]].
