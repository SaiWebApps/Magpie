# Magpie — CLAUDE.md

## Project
YouTube audio/video stash tool. Components:
- `magpie.user.js` — Tampermonkey userscript (injects download buttons on YouTube)
- `stash_form.js` — The Stash form, shared by the YouTube buttons and the app's "+"
- `magpie_server.py` — Local HTTP server (runs yt-dlp downloads, streams NDJSON progress)
- `magpie_jobs.py` — Download queue: every stash is a job saved to SQLite
- `magpie_tools.py` — The bundled, pinned yt-dlp, ffmpeg, ffprobe and deno
- `magpie_paths.py` — Where Magpie keeps its files on each OS
- `magpie_ibroadcast.py` — iBroadcast backup module
- `magpie_tags.py` — Writing audio tags, and the {Album}_{Track} names the library compares against
- `magpie_library.py` — Song index (beets) of the library folders, paired with iBroadcast tracks; rename, delete, Sync view
- `desktop/` — Magpie.app (Tauri): the library window and menu bar icon; keeps the server running on 127.0.0.1:7865

## STOP — DEPLOY CHANGES YOURSELF
After editing ANY file in this project, deploy the change. Never ask the user to do it.

- **JS changes (`magpie.user.js`, `stash_form.js`):** In Brave, Tampermonkey runs `magpie-disk.user.js`,
  a stub whose `@require file:///Applications/Magpie/…` lines load both scripts
  from disk, so edits are live after a YouTube page reload. Bump `@version` in
  `magpie.user.js` on every change anyway: URL installs (`http://127.0.0.1:7865/magpie.user.js`)
  only update when it increases. `stash_form.js` is also part of the app, so a change
  to it needs `make install` too.
  - The stub's header must match `magpie.user.js`'s `@match`/`@grant`/`@connect`/`@run-at`:
    Tampermonkey ignores the header of a `@require`d file. Change one, change both.
  - Never claim the browser runs new code without evidence. After the user reloads,
    the server log (`~/Library/Logs/Magpie/magpie.log`) shows `GET /jobs?url=…` from the page.

- **Python changes (`magpie_server.py`, `magpie_jobs.py`, `magpie_tools.py`, `magpie_paths.py`,
  `magpie_ibroadcast.py`, `magpie_tags.py`, `magpie_library.py`):** Restart the server yourself
  (Magpie.app runs it from this checkout and starts it again within seconds):
  ```
  make -C /Applications/Magpie restart
  ```
  Then verify it came back:
  ```
  curl -sf http://127.0.0.1:7865/health
  ```

- **Desktop app changes (`desktop/`):** Rebuild and reinstall Magpie.app yourself:
  ```
  make -C /Applications/Magpie install
  ```
  It ends by waiting for the server's health check.

- **Never say** "restart the server", "reload the script", "bump the version", or any variant.
  Do it. Report that you did it.

## MEMORY LOCATION
All memories for this project live in `/Applications/Magpie/.memory/`.
The index is `/Applications/Magpie/.memory/MEMORY.md`.
Always read and write memories there — never in the default `~/.claude-work/projects/` path.

## STOP — FEATURE PARITY
When adding a new UI element (button, panel, control) that parallels an existing one:
1. List every feature the existing element has (format selector, progress display, label updates, error handling, hover states)
2. Present the feature list to the user BEFORE writing code
3. The new element MUST implement every listed feature
4. If a feature is intentionally omitted, state which one and get explicit user approval

## STOP — BROWSER TEST REQUIRED
Before declaring any UI change "done" or "working":
1. State explicitly: "I have NOT tested this in a browser."
2. Provide a test plan with concrete steps the user can follow
3. Never use the words "working", "done", "complete", or "fixed" for UI code without browser verification
4. Label all UI claims as UNVERIFIED until browser-tested

## STOP — DESIGN DEVIATION REQUIRES APPROVAL
When the user requests a specific UI pattern (e.g., "dropdown button"):
1. If you plan to implement a DIFFERENT pattern (e.g., "split button + popover"), STOP
2. Describe the deviation: "You asked for X. I plan to build Y instead because [reason]."
3. Wait for explicit approval before writing any code
4. "I think this is better" is NOT approval

## STOP — STATE ISOLATION
Every new UI component that stores state (localStorage, sessionStorage, cookies, globals):
1. Must use a unique key that includes the component's identity
2. Must NOT reuse any key from another component
3. Before writing the code, list all existing state keys and confirm no collision

## STOP — BATCH EDIT COMMUNICATION
When making more than 3 file edits in sequence:
1. STOP after the 3rd edit
2. Summarize what was changed and what remains
3. Continue only after presenting the summary
4. Never make more than 5 edits without a user-facing status message
