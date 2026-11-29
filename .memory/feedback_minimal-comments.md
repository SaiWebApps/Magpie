---
name: feedback_minimal-comments
description: Comments only for a reason or constraint the code can't show; no docstrings that restate code, no history; obey the residue hook without asking
metadata:
  type: feedback
---

A comment exists only to tell the reader what the code cannot: a non-obvious reason or constraint. Don't write docstrings that restate what a function does, don't describe callers or past behavior, and don't comment every function.

**Why:** on 2026-11-28 I put a docstring on nearly every new server function, the process-residue hook flagged history ("older Stash buttons") twice, and I asked the user instead of deleting it. The user: "Obey the hook… WHY DO YOU KEEP ADDING SO MANY COMMENTS? What is the purpose of a comment?"

**How to apply:** before writing a comment, ask whether a reader could get it from the code itself; if yes, leave it out. When the residue hook flags text, delete it and move on, without asking. Related: [[feedback_no-process-residue]].
