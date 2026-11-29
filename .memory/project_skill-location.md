---
name: project_skill-location
description: Magpie's skills live in the project at /Applications/Magpie/.claude/skills, not in the user-level ~/.claude-work/skills; Magpie.app replaces the old music skills
metadata:
  type: project
---

Skills built for Magpie live in `/Applications/Magpie/.claude/skills/<name>/`, never under `~/.claude-work/skills/`. The user wants them in the project, and wants them moved rather than copied.

Magpie.app and `magpie_library.py` replace the old music skills (musicdiff, musicsync, musicdedupe): the Sync view compares, its actions fix, and in-place `update_track` edits leave no duplicates.

**Why:** the user wants project tooling inside the project; user-level skills are for things they want in every project.

**How to apply:** create and edit Magpie skills under `.claude/skills/` in this repo. `.claude/` is git-ignored here, so they aren't committed. Don't recreate the music skills; library work goes through Magpie.app's server endpoints (`/library/*`). Related: [[reference_ibroadcast-library-api]].
