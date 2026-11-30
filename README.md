# Magpie

YouTube audio and video stash. Adds **Stash** and **Stash Playlist** buttons to
YouTube that open the Stash form: the song's title, artist and album, where
it's saved, and the rule that names the file. Magpie downloads it, writes
those details into the file, and backs songs up to iBroadcast.

Three parts: a Tampermonkey userscript (the buttons), a local Python server
(calls yt-dlp), and Magpie.app (the library window and menu bar icon). The
Stash form is one file, `stash_form.js`, shared by the YouTube buttons and the
app's **+** button.

## Requirements

- macOS (the server itself also runs on Windows and Linux)
- Python 3.9 or later
- [Tampermonkey](https://www.tampermonkey.net/) browser extension

Magpie brings its own pinned copies of [yt-dlp](https://github.com/yt-dlp/yt-dlp),
[ffmpeg/ffprobe](https://ffmpeg.org/) and [deno](https://deno.com) (the
JavaScript runtime yt-dlp needs for YouTube). They download on first use, or
with `make check`, each verified against its published SHA-256, into Magpie's
own folder. Nothing on your PATH is used, so a Homebrew or system install
never changes which version runs.

## Install

```bash
# 1. Clone or copy to /Applications/Magpie (or anywhere you like)

# 2. Build and install Magpie.app (needs Python 3.11+, Node and Rust)
make install

# 3. Verify the server is running
make status
```

`make install` installs `/Applications/Magpie.app`. The app keeps the Magpie
server running on `127.0.0.1:7865` and lives in the menu bar. With "Open at
login" on in Settings, it starts at login with no window or Dock icon. Closing
its window (⌘Q, ⌘W or the red button) leaves it in the menu bar; it has a Dock
icon only while the window is open, and quits from the menu bar icon's menu.
Its window lists every song in your library folders, renames and deletes songs
here and in iBroadcast together, and shows anything that differs between the
two in its Sync view.

Then install the userscript by opening this URL with Tampermonkey enabled:

```
http://127.0.0.1:7865/magpie.user.js
```

Tampermonkey shows its install screen. Click **Install**.

**Install from that URL, not by pasting the file.** A pasted copy is a snapshot:
edit `magpie.user.js` afterwards and the browser keeps running the old text with
no sign anything is stale. Installed from the URL, Tampermonkey re-reads the
file from the Magpie server, so changes actually reach the browser.

After editing `magpie.user.js` or `stash_form.js`, bump `@version` at the top
of `magpie.user.js` — Tampermonkey only applies an update when the version
increases — then either wait for its update check or force one from the
Tampermonkey dashboard.

For development, `magpie-disk.user.js` loads both files straight from
`/Applications/Magpie`, so an edit is live after a page reload. It needs
"Allow access to file URLs" on for Tampermonkey; install it from
`http://127.0.0.1:7865/magpie-disk.user.js` and turn the URL-installed script
off.

Reload any YouTube video — the **Stash** button appears in the action bar.

## Where Magpie keeps its files

| | macOS | Windows | Linux |
|---|---|---|---|
| config, job database, iBroadcast login | `~/Library/Application Support/Magpie/` | `%LOCALAPPDATA%\Magpie\` | `~/.config/magpie/` (config), `~/.local/share/magpie/` (data) |
| log (`magpie.log`) | `~/Library/Logs/Magpie/` | `%LOCALAPPDATA%\Magpie\Logs\` | `~/.local/state/magpie/log/` |
| bundled tools | `~/Library/Application Support/Magpie/bin/` | `%LOCALAPPDATA%\Magpie\bin\` | `~/.local/share/magpie/bin/` |

On Linux, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `XDG_STATE_HOME` move these as
usual. On macOS, files from older versions in `~/.config` (`magpie.json`,
`magpie-jobs.sqlite3`, `magpie-ibroadcast*.json`) move here on the first start.
They are the files Magpie was using, so they win: a file already here from an
older install is kept beside them as `<name>.before-move`.

## Download location

Save folders live in `config.json` in the folder above. The server writes it
with these defaults the first time it starts — your Music and Movies folders on
macOS, Music and Videos elsewhere (Windows follows folder redirection, such as
OneDrive; Linux follows `~/.config/user-dirs.dirs`):

```json
{
  "audio_dir": "/Users/you/Music",
  "video_dir": "/Users/you/Movies"
}
```

Edit either path to move where files land. The config is read fresh on every
stash, so **no restart is needed** — the next download uses the new folder.

Rules:

- Paths must be absolute. `~` is expanded; relative paths are ignored.
- The folder is created if it doesn't exist.
- A missing or malformed config falls back to the defaults rather than failing
  the download. Check `make logs` if a path seems to be ignored.
- The Stash form's **Save to** picks another library folder, or any folder
  (which then joins the library folders), for one stash.

To point somewhere else entirely:

```json
{
  "audio_dir": "/Users/you/Downloads/Stashed",
  "video_dir": "/Volumes/External/Video"
}
```

### Auto-adding to the Music app

The default `~/Music` is a plain folder — files land there but the Music app
won't import them. To have macOS pick them up automatically, point `audio_dir`
at the Music app's watched folder instead:

```json
{
  "audio_dir": "/Users/you/Music/Music/Media.localized/Automatically Add to Music.localized"
}
```

That folder only exists once you've opened the Music app at least once.

## iBroadcast backup

Magpie can push stashed audio to your [iBroadcast](https://ibroadcast.com)
library, so a track is on your phone and in CarPlay without another step.

Authorize once:

```bash
make ibroadcast-login
```

That prints a short code and a URL. Open the URL, enter the code, done. The
token is saved as `ibroadcast-token.json` in Magpie's data folder (see the
table above): permissions `600` on macOS and Linux, encrypted for your
Windows account on Windows. It refreshes itself from then on.

Check it any time:

```bash
make ibroadcast-status
```

What it does and doesn't do:

- **Edits reach iBroadcast.** Changing a song's title, artist or album in
  Magpie changes its iBroadcast track in place. Deleting a song in Magpie
  deletes its track too, unless **Delete from iBroadcast too** is off in
  Settings; then the track stays and shows as only in iBroadcast.
- **Audio only.** MP4 video stashes are never sent; iBroadcast is a music
  service.
- **Duplicates are skipped.** A file counts as already there only when your
  iBroadcast library lists it (same checksum, or same title and exact size),
  so re-stashing a track you already have uploads nothing. Magpie's own
  record of what it sent is not enough on its own: iBroadcast sometimes
  accepts an upload and never lists it, and that file gets sent again.
- **A failed upload never fails a stash.** The local file is already saved by
  then. The button says so, and the reason is one hover away.
- **✅ means iBroadcast lists the track.** iBroadcast accepts an upload before
  it processes it, and a new track can take a minute or more to appear.
  Magpie waits until your library shows it, checking every 2 seconds,
  and gives up after 15 minutes with a warning instead of a ✅.

The Stash button shows `⌛ Backing up…` during the upload and `⌛ Waiting for
iBroadcast…` until the library lists it, then one of these, with the message
on the line below the video:

| Button | Message | Meaning |
|---|---|---|
| ✅ Saved | `Saved to Music · backed up to iBroadcast` | uploaded, and your library lists it |
| ✅ Saved | `Saved to Music · already in iBroadcast` | you already had it |
| ✅ Saved | `Saved to Music` | backup is off |
| ✅ Saved | `Saved to Music · waiting for iBroadcast to show it` | accepted, but not listed after 15 minutes |
| ✅ Saved (not backed up) | `Saved to Music · not backed up yet` | the local file is fine, the upload isn't |
| ✅ Saved (not backed up) | `Saved to Music · not backed up` | Magpie isn't connected to iBroadcast |

## The Stash form

The YouTube buttons and the app's **+** open the same form:

- **Audio / Video**, remembered for the next stash.
- **Title, Artist, Album**: the record. They start from what YouTube
  reports (YouTube Music songs carry artist and album; other videos only a
  title), and Artist and Album suggest what's already in your library. A
  video has a Title only. A track number YouTube Music reports, or a song's
  place in a playlist, is written into the file without being shown.
- **Save to**: your library folders, **Choose Folder…**, and **A folder for
  each Album**, which saves a song into a folder named after its album.
- **Name**: the rule that names the file, built from Title, Artist and Album
  and the text between them with **＋**. The line under it is exactly where
  the file will land. Text between two fields appears only when both have a
  value, so an empty album leaves no stray separator.

A playlist lists each video with its title and file name; Album starts as the
playlist's name and each song's track number is its place in the playlist.
Stashing a song that's already saved, or already in iBroadcast, asks before
replacing or uploading a second copy.

The format, the name rule and **A folder for each Album** are kept in
`config.json` (`stash_format`, `name_rule`, `album_folders`), so the app and
the YouTube buttons always show the same ones. The name rule and **A folder
for each Album** are in Settings too.

The record is written into the file's details before it uploads, so
iBroadcast and the Music app file it under the right title, artist and album.
Tagging is a stream copy: the audio is never re-encoded. A tagging failure
never fails a stash.

A link dropped on the app's window stashes at once, with its record from what
YouTube reports and the file named by the rule.

### The library

The library window and its Sync view take each song's title, artist and
album from its file, never from its file name. Editing a song changes those
details in the file, renames the file by the name rule, and sends the change
to iBroadcast. The Sync view lists every song whose title or album differs
from its iBroadcast track, with **Use This Mac's** and **Use iBroadcast's**.

## Settings

| Setting | `config.json` | |
|---|---|---|
| Songs, Videos | `audio_dir`, `video_dir` | where stashes land |
| A folder for each Album | `album_folders` | |
| Largest video size | `video_max_height` | `0` (Best), `2160`, `1440`, `1080` or `720` |
| File name | `name_rule` | |
| Other folders | `library_folders` | more folders the library lists |
| Back up songs automatically | `ibroadcast_upload` | |
| Delete from iBroadcast too | `ibroadcast_delete` | on by default |
| Open at login | | the app's login item |

Settings also shows whether the Stash buttons on YouTube are on: they are once
a YouTube page has asked Magpie about its video.

## When something fails

Failures stay on screen: the button holds `⚠️ Not saved` (or `⚠️ Partly
saved` for a playlist) until you start another stash, and the line below the
video says what happened and offers the button that helps — **Try Again**,
**Connect iBroadcast…**, **Choose a Folder**. A failed backup never means a
failed stash: if the message starts with `Saved to`, your local file is
already on disk.

To turn backup off, switch off **Back up songs automatically** in Settings
(`ibroadcast_upload` in `config.json`).

It's on by default. Until iBroadcast is connected, each stash says
`not backed up`, so a missing backup never passes for a finished one.

## Usage

1. Go to any YouTube video
2. Click **Stash** in the action bar, or **Stash Playlist** next to a playlist
3. Check the record and where it will land, then click **Stash**
4. Progress shows on the button (Waiting its turn, Downloading, Converting, Backing up, Waiting for iBroadcast)
5. The result appears below the video when done

### Leaving the page

A stash keeps going after you leave. Each one is a job the server saves
before it starts (`jobs.sqlite3` in Magpie's data folder), so closing the tab, moving
to another video or even restarting the server doesn't stop it. Jobs left
unfinished when the server stops pick up again when it starts.

Come back to the video and the button shows where the job is — `⌛ Converting…`,
`✅ Saved` with where it went, or the failure and what to do about it.
Finished jobs are shown this way for 24 hours. The server runs up to three
jobs at once; any more wait their turn as `⌛ Waiting its turn…`.

## Makefile targets

```
make install     Build and install Magpie.app, and start it
make uninstall   Quit Magpie and stop it starting at login
make reinstall   Full reinstall
make app         Build Magpie.app (server bundled inside) without installing
make deps        Create Magpie's Python venv with requirements.txt
make start       Start Magpie, which starts the server
make stop        Quit Magpie, which stops the server
make restart     Restart the server (Magpie starts it again within seconds)
make status      Check if server is running
make check       Install any missing bundled tool and check each one runs
make logs        Tail the server log
make test        Run the server tests (no network; never touches the live server)

make ibroadcast-login    Authorize iBroadcast backup (one time)
make ibroadcast-status   Check the iBroadcast connection
```

## Troubleshooting

```bash
make logs        # watch the server log
make status      # check if server is responding
make restart     # restart if stuck
```

The server runs on `http://127.0.0.1:7865` and writes its log to `magpie.log`
in the log folder above (`~/Library/Logs/Magpie/` on macOS).
