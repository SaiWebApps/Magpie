---
name: reference-floorplan
description: Magpie has a floorplan map at /Applications/Magpie/floorplan/ (gitignored); how it was built, what it can't see, how to refresh it
metadata:
  type: reference
---

A floorplan of the whole codebase lives at `/Applications/Magpie/floorplan/` (built 2026-11-22 from full reads of every file). It ignores itself in git, so it is not in the repo history.

- `architecture.json`: 17 parts (Buttons on YouTube; Download server with children for requests, queue, tags, tools, paths; iBroadcast backup; Automatic checks), 5 external parts (YouTube, iBroadcast, GitHub releases, Job list SQLite, Music/Movies folders), 3 flows (stash a video, back up to iBroadcast, come back to a video), a 7-stop tour.
- `descriptions/*.json`: a name and description for each of the 14 code files.
- `CLAUDE.local.md` (personal, kept out of git through `.git/info/exclude`) tells new sessions to look things up with `node floorplan/query.mjs find|show|path|overview` first. Then read the files whole, per the no-search rule.
- Open: `node floorplan/serve.mjs` from the repo root (http://127.0.0.1:4378). Refresh after code changes: invoke /floorplan, which runs `refresh.mjs`.

What the scanner can't see, so it was added by hand:
- The server's endpoints. `magpie_server.py` dispatches by hand in `do_GET`/`do_POST` (BaseHTTPRequestHandler), so the scan finds 0 routes. The userscript → server links (`POST /jobs`, `GET /jobs/<id>/events`, `GET /jobs?url=`, `POST /check-dupe`, `GET /token`) are explicit edges. Add new endpoints there by hand too.
- `.claude/skills/{musicdiff,musicsync,musicdedupe}/*.py` are gitignored (`.claude/` is in `.gitignore`) and not on the map. They import `magpie_ibroadcast`, and musicsync imports `magpie_tags.set_tags`. See [[project-skill-location]].

Health: only 2 minor items. `magpie.user.js` is over 1,000 lines, and it has a fixed 127.0.0.1 address, which is by design.
