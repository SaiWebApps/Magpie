# Magpie — CLAUDE.md

## Project
YouTube audio/video stash tool. Components:
- `magpie.user.js` — Tampermonkey userscript (injects download buttons on YouTube)
- `stash_form.js` — The Stash form, shared by the YouTube buttons and the app's "+"
- `magpie_server.py` — Local HTTP server (runs yt-dlp downloads, streams NDJSON progress)
- `magpie_jobs.py` — Download queue: every stash is a job saved to SQLite
- `magpie_activity.py` — Activity list: every edit, move, delete and sync action, queued in SQLite, with Undo
- `magpie_tools.py` — The bundled, pinned yt-dlp, ffmpeg, ffprobe and deno
- `magpie_paths.py` — Where Magpie keeps its files on each OS
- `magpie_ibroadcast.py` — iBroadcast backup module
- `magpie_tags.py` — Writing audio tags into a file
- `magpie_library.py` — Song index (beets) of the library folders, paired with iBroadcast tracks; edit (tags + rename by the name rule), delete, differences from iBroadcast
- `desktop/` — Magpie.app (Tauri): the library window and menu bar icon; keeps the server running on 127.0.0.1:7865

## make is the only way in
Build, deploy and test only through the Makefile's targets. Never run the tools behind them yourself
(python, pip, npm, npx, vite, tsc, cargo, tauri).

Deploy every change yourself, in the same turn; never ask the user to:
- Python files: `make -C /Applications/Magpie restart`
- `desktop/` or `stash_form.js` (part of the app too): `make -C /Applications/Magpie install`
- `magpie.user.js`: bump its `@version` (Tampermonkey updates only when it increases), then
  `make -C /Applications/Magpie userscript`. The browser runs new code only once `~/Library/Logs/Magpie/magpie.log` shows `GET /jobs?url=…` from the page.

Tests run only through `make test`. Proof that something works is its `make test` output.

## Real only
Tests drive the real app, real YouTube and real iBroadcast: no fakes, mocks, stubs or saved pages,
and no app code added for tests. A test reads this machine's setup from the app (folders,
where it is installed) and changes only what it created.

Live iBroadcast tests use a test account, never the app's login: `IBROADCAST_TEST_*` environment
variables or `.env.test` (see `.env.test.example`). The runner checks iBroadcast's account ID
against `IBROADCAST_TEST_EXPECTED_USER_ID` before accessing music and passes the verified
credential to its workers. First-time authorization uses `make ibroadcast-test-login`.

Deleting one iBroadcast track permanently empties the account's entire trash. In live tests,
hold `ibroadcast_trash()` from the first trash operation through assertions and cleanup.
`ib_delete` and `delete_track` take the same lock for upload cleanup. The lock coordinates
processes on one machine; simultaneous runs on separate machines need separate test accounts.

## UI
Build the design the user asked for. To build a different one, describe it and get a yes first.
