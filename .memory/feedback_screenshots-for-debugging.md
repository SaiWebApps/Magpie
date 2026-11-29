---
name: feedback_screenshots-for-debugging
description: Take headless screenshots only to debug or verify, never as a show-and-tell step; how to reach the live server from headless Chromium
metadata:
  type: feedback
---

On 2026-11-27 the user said "Stop with the screenshots", then "don't stop the screenshots if you're actually using that for debugging."

**Why:** screenshot rounds cost time; they're welcome only when they find or confirm a problem (one caught a title lookup taking 8.4 s).

**How to apply:** screenshot when checking a fix or hunting a bug, and say what it showed; don't add screenshot passes just to display work. For the desktop UI with live data: the sandbox blocks a Vite dev server, so serve `desktop/dist` through Playwright `page.route` on `http://localhost:1420` (an origin the server allows) and launch the cached chrome-headless-shell with `--disable-features=LocalNetworkAccessChecks,...`. Only read; never press buttons that edit the library. Related: [[feedback_no-extra-ui-text]].
