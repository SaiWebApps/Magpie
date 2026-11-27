---
name: feedback_no-command-line-in-ux
description: Magpie's UI (app, Stash button, server messages) must never tell users to run commands, edit files, or read logs; every problem gets plain words and a button
metadata:
  type: feedback
---

No user-facing text in Magpie may send the user to the command line or to internals: no `make …`, no terminal, no file paths to edit (config.json), no "check the log", no URLs/ports like 127.0.0.1:7865, no HTTP codes, no raw yt-dlp output, no jargon (server, token, OAuth, beets). Each error says what happened and what to do, with an in-app action (Connect iBroadcast, Try Again, Choose Folder…). Whatever the app can do itself (restart the server, install tools, sign in), it does.

**Why:** the user (2026-11-27) called "Magpie's server is not answering at http://127.0.0.1:7865. Start it with: make start" a horrible user experience; the users are non-developers.

**How to apply:** before shipping any UI or server message change, run the UX governor (the user-advocate agent with this policy) over every pathway and fix what it flags. Developer detail goes to the log only. Related: [[feedback_no-handoffs]].
