---
name: feedback_no-unrequested-changes
description: Build exactly what the user asked; never alter displayed data (e.g. trimming "Album_" from names) or add behavior they didn't request
metadata:
  type: feedback
---

Show data exactly as it is and build only what was asked. On 2026-11-27 the Magpie table hid the "Album_" prefix in the Name column; the user said "Do not modify the names. Show the names exactly as is on local device. Stop doing extra stuff I don't tell you to do."

**Why:** the mockup's trimmed names were my invention, not the user's request, and I carried it into the app without asking.

**How to apply:** names, paths and values appear verbatim. Folders show their absolute path (e.g. `/Users/sairambkrishnan/Movies`), never a short label like "Music"/"Movies"/"Videos". Mockups use the user's real data (fetch `/folders`, `/library`), not invented placeholders. Any change beyond the literal request (reformatting, hiding parts, extra fields, new behavior) needs the user's explicit yes first. Related: [[feedback_no-extra-ui-text]].
