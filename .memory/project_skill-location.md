---
name: project_skill-location
description: Magpie's skills live in the project at /Applications/Magpie/.claude/skills, not in the user-level ~/.claude-work/skills; the music skills were replaced by Magpie.app
metadata:
  type: project
---

Skills built for Magpie live in `/Applications/Magpie/.claude/skills/<name>/`, never under `~/.claude-work/skills/`. The user wants them in the project, and wants them moved rather than copied.

On 2026-11-27 the three music skills (musicdiff, musicsync, musicdedupe) were moved to the Trash (`~/.Trash/music*-skill-20261127`). Magpie.app and `magpie_library.py` replace them: the Sync view does musicdiff's comparison, its actions do musicsync's fixes, and in-place `update_track` edits mean re-uploads no longer leave duplicates for musicdedupe to delete. See [[project_desktop-app-plan]].

**Why:** the user wants project tooling inside the project; user-level skills are for things they want in every project.

**How to apply:** create and edit Magpie skills under `.claude/skills/` in this repo. `.claude/` is git-ignored here, so they aren't committed. Don't recreate the music skills; library work goes through Magpie.app's server endpoints (`/library/*`). Related: [[reference_ibroadcast-library-api]].
