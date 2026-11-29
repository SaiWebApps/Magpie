---
name: reference-floorplan
description: Magpie has a floorplan map at /Applications/Magpie/floorplan/ (gitignored); what its scanner can't see and how to refresh it
metadata:
  type: reference
---

A floorplan of the codebase lives at `/Applications/Magpie/floorplan/`. It ignores itself in git.

- `architecture.json` holds the parts, external parts, flows and tour; `descriptions/*.json` a name and description per code file.
- `CLAUDE.local.md` (kept out of git through `.git/info/exclude`) tells sessions to look things up with `node floorplan/query.mjs find|show|path|overview` first, then read the files whole.
- Open: `node floorplan/serve.mjs` from the repo root (http://127.0.0.1:4378). Refresh after code changes with /floorplan, which runs `refresh.mjs`.

What the scanner can't see, so it is drawn by hand: the server's endpoints. `magpie_server.py` dispatches by hand in `do_GET`/`do_POST`, so the scan finds 0 routes, and the userscript/Stash form → server links (`POST /jobs`, `GET /jobs/<id>/events`, `GET /jobs?url=`, `POST /stash/preview`, `POST /link/details`, `GET /token`) are explicit edges. Add new endpoints there by hand too.
