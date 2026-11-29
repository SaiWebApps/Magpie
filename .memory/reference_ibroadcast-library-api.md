---
name: reference_ibroadcast-library-api
description: iBroadcast library API facts verified live — library mode works with the upload token, size is exact upload bytes, edits keep the MD5, re-upload never replaces, update_track edits in place, new albums/artists need create_album/create_artist first
metadata:
  type: reference
---

Verified against the live account (2026-11-10 and 2026-11-27) through `magpie_ibroadcast.py`:

- `POST https://library.ibroadcast.com` with `mode: library` works even with a token scoped only `user.account:read user.upload`.
- Track `size` = exact byte count of the uploaded file, so it can pair an MD5 with a track.
- Track `path` is empty; the `file_path` upload field is not stored.
- The checksum index (`POST upload.ibroadcast.com`) is a bare MD5 list with no track ids.
- Metadata edited in iBroadcast does **not** change the MD5 (iBroadcast keeps the original file), so the same bytes can carry different title/album there.
- Re-uploading a file with the same name does **not** replace the old copy, despite iBroadcast's docs. Deleting a copy takes `mode: trash` (tracks: [ids]) then `mode: empty_trash` **with the same `tracks` ids**; without the ids it reports "No songs removed".

In-place edits need the scopes `user.library:read user.library:write` (`magpie_ibroadcast.update_tracks`, `POST api.ibroadcast.com/update_track`, the web editor's request, not in the public API):
- `{"tracks": [{"file_id": <track id>, "title": "..."}]}` changes the title in place; track id, plays and album stay.
- `{"file_id", "album_id": <existing album>, "album": "<its name>"}` moves a track into an existing album.
- `{"file_id", "album": "<name with no album yet>"}` without `album_id` is **accepted and ignored**; likewise a new `artist` name. The web editor first calls `create_album` {name, artist_id} → `album_id` or `create_artist` {name} → `artist_id`, then `update_track` with that id; plays stay. An album left empty disappears; an empty artist stays.
- `status` mode returns `status.lastmodified`, which changes with every edit; Magpie.app polls it every 5 minutes.
- Streams for this (non-Premium) account are 128 kbps.

Related: [[reference_shell-proxy-localhost]].
