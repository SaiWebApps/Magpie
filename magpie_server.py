#!/usr/bin/env python3
"""Magpie HTTP server.

Endpoints:
  GET  /health            — liveness check, returns {"ok": true}
  GET  /token             — returns the auth token (only from 127.0.0.1)
  POST /jobs              — queues a download, returns the job at once (202)
  GET  /jobs?url=<page>   — newest video and playlist job for a YouTube page
  GET  /jobs/recent       — every unfinished stash, and recent failed ones
  GET  /jobs/<id>         — one job: state and latest message
  GET  /jobs/<id>/events  — streams a job's progress as NDJSON until done
  POST /link/title        — the title of the video or playlist a link opens
  POST /link/details      — a link's title, artist, album and track, or a playlist's videos
  POST /stash/preview     — where the Stash form's files will land, and whether one exists
  POST /choose-folder     — the Mac's folder picker, for the Stash form on YouTube
  GET  /stash_form.js     — the Stash form, shared by the app and the YouTube buttons
  GET  /magpie.user.js    — the userscript, for Tampermonkey to install and update
  GET  /settings          — the settings a person can change in the app
  POST /settings          — change some of them
  GET  /ibroadcast        — the iBroadcast connection
  POST /ibroadcast/connect, /ibroadcast/disconnect
  GET  /folders           — the library folders and the two defaults
  POST /folders           — put a folder on the list
  POST /folders/remove    — take a folder off the list (files untouched)
  POST /folders/default   — make a listed folder the audio or video default
  GET  /library           — every indexed song with its iBroadcast pairing
  POST /library/pair      — pair unpaired songs with iBroadcast tracks now
  POST /library/edit      — change a song's title, artist and album: its tags, its file
                            name (by the name rule) and its iBroadcast track
  POST /library/move      — move a song's file into another folder
  POST /library/delete    — Trash songs' files, and delete their tracks for good
                            when "Delete from iBroadcast too" is on
  POST /library/backup    — back up one song to iBroadcast now
  GET  /library/waveforms — every song's waveform read so far, and how many wait
  GET  /library/sync      — every difference between the folders and iBroadcast
  POST /library/sync/apply — resolve differences: use_ibroadcast, send, upload,
                            delete, delete_remote, download
  GET  /activity          — every download, edit, move, delete and sync action
                            of the last 30 days, newest first
  POST /activity          — queue an edit, move, delete or sync action
  POST /activity/undo     — undo an edit, move or delete (the newest without an id)
  POST /activity/retry    — run a failed entry, or its failed Undo, again

Downloads run as jobs (magpie_jobs.py), so closing the page that started one
does not stop it, and jobs unfinished at shutdown resume on the next start.
Changes to the library run the same way, as activity entries (magpie_activity.py).

yt-dlp, ffmpeg, ffprobe and deno are Magpie's own pinned copies
(magpie_tools.py), run directly with no shell. yt-dlp reports progress and
the files it wrote as JSON lines, read with json rather than parsed as text.

Files live where magpie_paths.py says for this OS: config.json (save folders
and options, re-read on every stash), the job database, the iBroadcast
token, and the log, magpie.log.

Auth: a Bearer token generated on startup, printed to stdout and written to
the server-token file in the state folder.
"""

import datetime
import json
import os
import secrets
import shlex
import socket
import socketserver
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from threading import Lock, Thread

import magpie_activity
import magpie_ibroadcast
import magpie_jobs
import magpie_library
import magpie_paths
import magpie_tags
import magpie_tools

# Created in main(), so importing this module opens no database and starts
# no threads.
JOBS = None
RUNNER = None
ACTIVITY = None
ACTIVITY_RUNNER = None

# The song index and the watcher that keeps it current, when beets and
# watchdog are installed. Also created in main().
LIBRARY = None
WATCHER = None
EDITOR = None
WAVEFORMS = None

CONNECTION = magpie_ibroadcast.Connection(lambda m: dlog(m))

# How often to ask iBroadcast whether its library changed (one small status
# request); the differences are recounted only when it did.
REMOTE_CHECK_SECONDS = 5 * 60

VERSION = "2.0-http"

DIRS = magpie_paths.DIRS

# Served at /magpie.user.js so Tampermonkey can install and update the script
# from this checkout.
SCRIPT_DIR = Path(__file__).resolve().parent
USERSCRIPT_PATH = SCRIPT_DIR / "magpie.user.js"
STASH_FORM_PATH = SCRIPT_DIR / "stash_form.js"

# Destination folders. These are the fallbacks; load_config() lets the JSON
# file at CONFIG_PATH override either one without touching this file.
CONFIG_PATH = DIRS.config_file
DEFAULT_AUDIO_DIR = DIRS.music()
DEFAULT_VIDEO_DIR = DIRS.videos()

# With no login stored, each stash says it was not backed up and carries on.
DEFAULT_IBROADCAST_UPLOAD = True

# Empty means yt-dlp chooses YouTube's player clients itself, which tracks
# YouTube's changes better than any fixed list here. Set youtube_player_client
# in the config to force one (see `yt-dlp --extractor-args help`).
DEFAULT_YT_PLAYER_CLIENT = ""

# "Largest video size": the tallest video a stash downloads, 0 for the best
# YouTube has.
VIDEO_HEIGHTS = (0, 2160, 1440, 1080, 720)

LOG_PATH = DIRS.log_file
TOKEN_PATH = DIRS.server_token
LISTEN_HOST = "127.0.0.1"
# MAGPIE_PORT moves the server for an isolated run (a test of the bundled
# server); the Stash button always calls 7865.
LISTEN_PORT = int(os.environ.get("MAGPIE_PORT") or 7865)

# Pages allowed to call the server from a browser: YouTube (the Stash
# button), and the desktop app's window (tauri://localhost on macOS and
# Linux, http://tauri.localhost on Windows, and Vite's dev server).
ALLOWED_ORIGINS = {"https://www.youtube.com", "https://youtube.com",
                   "tauri://localhost", "http://tauri.localhost", "http://localhost:1420"}

AUTH_TOKEN = secrets.token_urlsafe(32)

# yt-dlp is told to print each event as one JSON object per line: download
# progress, postprocessor progress, and the final path of every file it wrote.
DOWNLOAD_TEMPLATE = 'download:{"kind": "download", "progress": %(progress)j}'
POSTPROCESS_TEMPLATE = 'postprocess:{"kind": "postprocess", "progress": %(progress)j}'
FILE_TEMPLATE = 'after_move:{"kind": "file", "path": %(filepath)j}'

POSTPROCESS_PHASES = {
    "ExtractAudio": "extracting",
    "Merger": "merging",
    "FixupM4a": "fixing",
    "FixupM3u8": "fixing",
    "FixupTimestamp": "fixing",
    "FixupDuration": "fixing",
    "FixupDuplicateMoov": "fixing",
    "FixupStretched": "fixing",
}

# Longest stash name and playlist-item filename, in characters. Leaves room
# for the folders above them inside Windows' 260-character path limit.
MAX_NAME = 150


# ---------------------------------------------------------------------------
# Logging and configuration
# ---------------------------------------------------------------------------

def dlog(msg):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] {msg}\n")
    except Exception as exc:
        sys.stderr.write(f"dlog failed: {exc}\n")


def display_path(p: Path) -> str:
    """A folder's place as Finder shows it: "Users › sam › Music"."""
    return " › ".join(Path(p).parts[1:]) or str(p)


# Folders shown by another name: Magpie saves videos into the Mac's Movies folder.
FOLDER_NAMES = {Path.home() / "Movies": "Videos"}


def folder_label(p: Path) -> str:
    return FOLDER_NAMES.get(Path(p)) or Path(p).name or str(p)


def user_error(message, action="retry"):
    """An error reply the app and the Stash button show as it is: plain words,
    plus the action whose button fixes it. Replies without an action are
    protocol errors that the screens show as a general failure."""
    return {"error": message, "action": action}


# What a person sees when YouTube refuses a download. yt-dlp's own output
# and the command line go to the log only.
YOUTUBE_REFUSED = ("YouTube wouldn't let Magpie download this. The video may be private, "
                   "age-restricted or not available where you are. Try again in a few minutes.")
TOOLS_FAILED = ("Magpie needs to download a few things the first time it's used, and couldn't. "
                "Check your internet connection, then try again.")
START_FAILED = "Magpie couldn't start the download. Try again."


def _coerce_dir(value, default: Path) -> Path:
    """A relative path is rejected rather than resolved, because the server's
    working directory is whatever started it — not something the user can
    reason about when editing the config."""
    if not isinstance(value, str) or not value.strip():
        return default
    p = Path(value.strip()).expanduser()
    if not p.is_absolute():
        dlog(f"config: {value!r} is not an absolute path; using {default}")
        return default
    return p


def _coerce_bool(value, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _coerce_str(value, default: str) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _coerce_height(value):
    return value if value in VIDEO_HEIGHTS and not isinstance(value, bool) else 0


# What the name rule can build a file name from. A track number is written
# into the file when Magpie knows one, but never names it.
RULE_FIELDS = ("title", "artist", "album")
DEFAULT_NAME_RULE = [{"field": "title"}]
MAX_RULE_PARTS = 12
MAX_RULE_TEXT = 20

UNUSABLE_IN_NAMES = '/\\:*?"<>|'


def _coerce_rule(value, default):
    if not isinstance(value, list) or not value or len(value) > MAX_RULE_PARTS:
        return default
    rule = []
    for part in value:
        if not isinstance(part, dict) or len(part) != 1:
            return default
        if part.get("field") in RULE_FIELDS:
            rule.append({"field": part["field"]})
        elif isinstance(part.get("text"), str):
            text = "".join(c for c in part["text"] if c not in UNUSABLE_IN_NAMES and ord(c) >= 32)
            if not text:
                return default
            rule.append({"text": text[:MAX_RULE_TEXT]})
        else:
            return default
    return rule if any("field" in part for part in rule) else default


def _coerce_format(value, default):
    return value if value in ("mp3", "mp4") else default


def _coerce_folders(value) -> list:
    if not isinstance(value, list):
        return []
    folders = []
    for item in value:
        folder = _coerce_dir(item, None)
        if folder is not None and folder not in folders:
            folders.append(folder)
    return folders


def _config_defaults():
    return {
        "audio_dir": DEFAULT_AUDIO_DIR,
        "video_dir": DEFAULT_VIDEO_DIR,
        "ibroadcast_upload": DEFAULT_IBROADCAST_UPLOAD,
        "ibroadcast_delete": True,
        "ibroadcast_delete_when": "now",
        "youtube_player_client": DEFAULT_YT_PLAYER_CLIENT,
        "library_folders": [],
        "name_rule": [dict(part) for part in DEFAULT_NAME_RULE],
        "album_folders": False,
        "stash_format": "mp3",
        "video_max_height": 0,
    }


def player_client_args(client):
    if not client or client.lower() in ("default", "none", "auto"):
        return []
    return ["--extractor-args", f"youtube:player_client={client}"]


def load_config():
    """Called on every stash so an edit takes effect on the next download without
    a server restart. A missing, unreadable, or malformed file falls back to
    the defaults — a bad config should never block a download."""
    defaults = _config_defaults()
    if not CONFIG_PATH.exists():
        return defaults
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        dlog(f"config: cannot read {CONFIG_PATH} ({exc}); using defaults")
        return defaults
    if not isinstance(data, dict):
        dlog(f"config: {CONFIG_PATH} is not a JSON object; using defaults")
        return defaults
    return {
        "audio_dir": _coerce_dir(data.get("audio_dir"), DEFAULT_AUDIO_DIR),
        "video_dir": _coerce_dir(data.get("video_dir"), DEFAULT_VIDEO_DIR),
        "ibroadcast_upload": _coerce_bool(data.get("ibroadcast_upload"),
                                          DEFAULT_IBROADCAST_UPLOAD),
        "ibroadcast_delete": _coerce_bool(data.get("ibroadcast_delete"), True),
        "ibroadcast_delete_when": data.get("ibroadcast_delete_when")
        if data.get("ibroadcast_delete_when") in magpie_library.DELETE_WHEN else "now",
        "youtube_player_client": _coerce_str(data.get("youtube_player_client"),
                                             DEFAULT_YT_PLAYER_CLIENT),
        "library_folders": _coerce_folders(data.get("library_folders")),
        "name_rule": _coerce_rule(data.get("name_rule"), [dict(part) for part in DEFAULT_NAME_RULE]),
        "album_folders": _coerce_bool(data.get("album_folders"), False),
        "stash_format": _coerce_format(data.get("stash_format"), "mp3"),
        "video_max_height": _coerce_height(data.get("video_max_height")),
    }


# Every change to config.json goes through this lock, so two requests that
# each read, change and write the file cannot lose one another's change.
_CONFIG_LOCK = Lock()


def read_config_file():
    """The config file as written, or {} when it is missing or unreadable.

    Changes start from this rather than from load_config(), so keys the user
    wrote by hand survive exactly as they are."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_config_file(data):
    """Replace config.json in one step, so a reader never sees half a file."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)


# ---------------------------------------------------------------------------
# Library folders
# ---------------------------------------------------------------------------

def library_folders(config):
    folders = []
    for folder in (config["audio_dir"], config["video_dir"], *config["library_folders"]):
        if folder not in folders:
            folders.append(folder)
    return folders


def folders_view(config):
    return {"folders": [{
        "path": str(folder),
        "name": folder_label(folder),
        "display": display_path(folder),
        "exists": folder.is_dir(),
        "audio_default": folder == config["audio_dir"],
        "video_default": folder == config["video_dir"],
    } for folder in library_folders(config)]}


def seed_library_folders(jobs):
    """Never filled by searching the disk, which would also find audio that
    Magpie did not download."""
    with _CONFIG_LOCK:
        raw = read_config_file()
        if "library_folders" in raw:
            return
        config = load_config()
        folders = library_folders(config)
        for saved in jobs.saved_paths():
            folder = Path(saved).parent
            if folder.is_absolute() and folder not in folders:
                folders.append(folder)
        raw["library_folders"] = [str(folder) for folder in folders]
        write_config_file(raw)
    dlog(f"library folders: {raw['library_folders']}")


def add_library_folder(path_text):
    """Returns user_error(...) or None."""
    folder = _coerce_dir(path_text, None)
    if folder is None or not folder.is_dir():
        return user_error("That isn't a folder Magpie can use. Choose a folder.", "choose_folder")
    with _CONFIG_LOCK:
        raw = read_config_file()
        listed = _coerce_folders(raw.get("library_folders"))
        if folder not in listed:
            raw["library_folders"] = [str(f) for f in listed + [folder]]
            write_config_file(raw)
    return None


def remove_library_folder(path_text):
    """Its files are never touched. Returns user_error(...) or None."""
    folder = _coerce_dir(path_text, None)
    config = load_config()
    if folder is None or folder not in library_folders(config):
        return user_error("That folder isn't in Magpie's list anymore.", "refresh")
    if folder in (config["audio_dir"], config["video_dir"]):
        kind = "audio" if folder == config["audio_dir"] else "video"
        return user_error(f"{kind.title()} downloads go to “{folder_label(folder)}”. "
                          f"Choose another folder for {kind} downloads first.", "none")
    with _CONFIG_LOCK:
        raw = read_config_file()
        raw["library_folders"] = [str(f) for f in _coerce_folders(raw.get("library_folders"))
                                  if f != folder]
        write_config_file(raw)
    return None


def set_default_folder(kind, path_text):
    """Returns user_error(...) or None. The old default stays on the list."""
    if kind not in ("audio", "video"):
        return {"error": "kind must be audio or video"}
    folder = _coerce_dir(path_text, None)
    config = load_config()
    if folder is None or folder not in library_folders(config):
        return user_error("That folder isn't in Magpie's list anymore.", "refresh")
    if not folder.is_dir():
        return user_error(f"Magpie can't find “{folder_label(folder)}”. Locate it first.", "locate_folder")
    with _CONFIG_LOCK:
        raw = read_config_file()
        raw["library_folders"] = [str(f) for f in library_folders(config)]
        raw[f"{kind}_dir"] = str(folder)
        write_config_file(raw)
    return None


def settings_view():
    config = load_config()
    return {"ibroadcast_upload": config["ibroadcast_upload"],
            "ibroadcast_delete": config["ibroadcast_delete"],
            "ibroadcast_delete_when": config["ibroadcast_delete_when"],
            "name_rule": config["name_rule"],
            "album_folders": config["album_folders"],
            "stash_format": config["stash_format"],
            "video_max_height": config["video_max_height"],
            "stash_buttons": DIRS.stash_buttons_seen.exists()}


def save_settings(body):
    with _CONFIG_LOCK:
        raw = read_config_file()
        for key in ("ibroadcast_upload", "ibroadcast_delete", "album_folders"):
            if isinstance(body.get(key), bool):
                raw[key] = body[key]
        if body.get("ibroadcast_delete_when") in magpie_library.DELETE_WHEN:
            raw["ibroadcast_delete_when"] = body["ibroadcast_delete_when"]
        if "name_rule" in body:
            rule = _coerce_rule(body["name_rule"], None)
            if rule is not None:
                raw["name_rule"] = rule
        if body.get("stash_format") in ("mp3", "mp4"):
            raw["stash_format"] = body["stash_format"]
        if body.get("video_max_height") in VIDEO_HEIGHTS and not isinstance(body.get("video_max_height"), bool):
            raw["video_max_height"] = body["video_max_height"]
        write_config_file(raw)
    dlog(f"settings: {body}")
    return settings_view()


def library_folder_for(folder, config):
    for listed in library_folders(config):
        if folder == listed or listed in folder.parents:
            return listed
    return None


def mark_stash_buttons_seen():
    """Only a Stash button asks GET /jobs?url=, once per YouTube page it is on."""
    seen = DIRS.stash_buttons_seen
    if seen.exists():
        return
    try:
        seen.write_text(datetime.datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        dlog("stash buttons: first request from a YouTube page")
    except OSError as exc:
        dlog(f"stash buttons: could not note the first request: {exc}")


# ---------------------------------------------------------------------------
# Records and file names
# ---------------------------------------------------------------------------

MAX_FIELD = 200


def clean_record(raw):
    raw = raw if isinstance(raw, dict) else {}
    record = {}
    for key in ("title", "artist", "album"):
        value = raw.get(key)
        record[key] = value.strip()[:MAX_FIELD] if isinstance(value, str) else ""
    track = raw.get("track")
    if isinstance(track, str) and track.strip().isdigit():
        track = int(track.strip())
    record["track"] = track if isinstance(track, int) and not isinstance(track, bool) and 0 < track < 10000 else 0
    return record


def field_text(record, field):
    return record.get(field) or ""


def render_name(rule, record):
    """Text between fields appears only between two fields that have a value,
    so an empty album leaves no stray separator."""
    out, pending = "", ""
    for part in rule:
        if "text" in part:
            pending += part["text"]
            continue
        value = field_text(record, part["field"])
        if not value:
            pending = ""
            continue
        if out:
            out += pending
        pending = ""
        out += value
    return out


def file_name(rule, record):
    """"" without a title, so the download takes YouTube's: names without one
    would collide."""
    if not record.get("title"):
        return ""
    name = render_name(rule, record)
    return sanitize(name) if name.strip() else ""


def stash_base(path_text, format, config):
    """Returns (folder, user_error or None)."""
    if not path_text:
        return (config["audio_dir"] if format == "mp3" else config["video_dir"]), None
    folder = _coerce_dir(path_text, None)
    if folder is not None and folder in library_folders(config):
        return folder, None
    if folder is None or not folder.is_dir():
        return None, user_error("Magpie can't find that folder. Choose another.", "pick_folder")
    return folder, None


def stash_dest(base, record, config):
    album = record.get("album") or ""
    if config["album_folders"] and album.strip():
        return base / sanitize(album)
    return base


def place_text(base, dest, name, format):
    parts = [folder_label(base), *(dest.relative_to(base).parts if dest != base else ())]
    return "/".join([*parts, f"{name}.{format}"])


def clean_entries(raw):
    entries = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            continue
        fields = clean_record({"title": item.get("title"), "track": item.get("track") or len(entries) + 1})
        entries.append({"url": url, "title": fields["title"], "track": fields["track"]})
    return entries


def unique_name(name, taken):
    """On macOS and Windows two names that differ only in case are one file,
    so a playlist's second "Me at the Zoo" after "Me at the zoo" becomes
    "Me at the Zoo (2)". taken holds the casefolded names given so far."""
    if not name:
        return name
    candidate, n = name, 2
    while candidate.casefold() in taken:
        suffix = f" ({n})"
        candidate = name[:MAX_NAME - len(suffix)] + suffix
        n += 1
    taken.add(candidate.casefold())
    return candidate


def plan_stash(record, entries, format, base, config):
    """Returns (dest folder, [(name, fields)]), one file per playlist entry."""
    dest = stash_dest(base, record, config)
    rule = config["name_rule"]
    if entries is None:
        return dest, [(file_name(rule, record), record)]
    files, taken = [], set()
    for entry in entries:
        fields = dict(record, title=entry["title"], track=entry["track"])
        files.append((unique_name(file_name(rule, fields), taken), fields))
    return dest, files


def duplicate_of(dest, name, format):
    found = []
    if name and (dest / f"{name}.{format}").exists():
        found.append("local")
    if name and format == "mp3" and name in magpie_ibroadcast.load_uploaded_names():
        found.append("ibroadcast")
    return found


def stash_preview(body):
    config = load_config()
    format = body.get("format") if body.get("format") in ("mp3", "mp4") else "mp3"
    base, error = stash_base(body.get("folder"), format, config)
    if error:
        return error
    record = clean_record(body.get("record"))
    entries = clean_entries(body.get("entries")) if body.get("playlist") else None
    dest, files = plan_stash(record, entries, format, base, config)
    places = [place_text(base, dest, name or "…", format) for name, _ in files]
    view = {"places": places, "found_in": []}
    if entries is None:
        view["name"] = files[0][0]
        view["found_in"] = duplicate_of(dest, files[0][0], format)
    return view


def choose_folder_dialog():
    """The Stash form on a YouTube page has no folder picker of its own.
    Returns None when cancelled; raises OSError off macOS."""
    if sys.platform != "darwin":
        raise OSError("no folder picker on this system")
    script = 'POSIX path of (choose folder with prompt "Save to")'
    proc = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip().rstrip("/") or None


# ---------------------------------------------------------------------------
# The song index
# ---------------------------------------------------------------------------

def library_rescan():
    if LIBRARY is None:
        return
    if WATCHER is not None:
        WATCHER.refresh()
    LIBRARY.scan(library_folders(load_config()))
    # Pair at once, so a folder's songs never show as only in iBroadcast while
    # pairing waits for the next check.
    if magpie_ibroadcast.load_token() is not None and LIBRARY.counts()["unpaired"]:
        try:
            library_pair()
        except magpie_ibroadcast.IBroadcastError as exc:
            dlog(f"library: pairing after rescan failed: {exc} ({exc.detail})")


def held_tracks():
    return ACTIVITY.held_tracks() if ACTIVITY is not None else set()


def library_pair():
    """Returns the counts, or raises IBroadcastError when iBroadcast cannot be
    reached or there is no login."""
    token = magpie_ibroadcast.usable_token(dlog)
    if token is None:
        raise magpie_ibroadcast.not_connected()
    return LIBRARY.pair(magpie_ibroadcast.fetch_library(token), magpie_ibroadcast.library_md5s(token),
                        exclude=held_tracks())


def purge_expired():
    """Finish the deletes whose 30 days are up."""
    if ACTIVITY is None or EDITOR is None:
        return
    cutoff = time.time() - magpie_library.HOLD_DAYS * 24 * 60 * 60
    for entry in ACTIVITY.deletes():
        if entry["created_at"] > cutoff or entry["state"] not in magpie_activity.FINISHED:
            continue
        try:
            EDITOR.purge([r for r in entry["undo"] or [] if not r.get("restored")])
        except magpie_ibroadcast.IBroadcastError as exc:
            dlog(f"activity {entry['id']}: finishing the delete waits: {exc} ({exc.detail})")
            continue
        ACTIVITY.update(entry["id"], purged=1, undo_state="")


def library_name_for(record):
    """A song's file name from its title, artist and album, by the name rule."""
    return file_name(load_config()["name_rule"], record)


def library_ffmpeg():
    return str(magpie_tools.tool_paths()["ffmpeg"])


def waveform_ffmpeg():
    """The bundled ffmpeg once it is installed, else None (waveforms wait)."""
    path = Path(magpie_tools.tool_paths()["ffmpeg"])
    return str(path) if path.is_file() else None


def start_library():
    """Without beets the server runs with no index."""
    global LIBRARY, WATCHER, EDITOR, WAVEFORMS
    if not magpie_library.AVAILABLE:
        dlog(f"library: unavailable ({magpie_library.MISSING_REASON})")
        return
    LIBRARY = magpie_library.SongIndex(log=dlog)
    EDITOR = magpie_library.LibraryEditor(LIBRARY, magpie_ibroadcast, magpie_tags,
                                          ffmpeg=library_ffmpeg, name_for=library_name_for, log=dlog,
                                          audio_dir=lambda: load_config()["audio_dir"],
                                          backup_on=lambda: load_config()["ibroadcast_upload"],
                                          delete_remote=lambda: load_config()["ibroadcast_delete"],
                                          delete_when=lambda: load_config()["ibroadcast_delete_when"],
                                          held_tracks=held_tracks)
    WAVEFORMS = magpie_library.WaveformWorker(LIBRARY, waveform_ffmpeg, dlog)
    LIBRARY.on_change = WAVEFORMS.poke
    WAVEFORMS.start()

    def after_connecting():
        if LIBRARY.counts()["unpaired"]:
            library_pair()
        EDITOR.retry_waiting(("connect_ibroadcast",))

    CONNECTION.on_connected = lambda: Thread(target=after_connecting, name="magpie-after-connect", daemon=True).start()
    try:
        WATCHER = magpie_library.FolderWatcher(LIBRARY, lambda: library_folders(load_config()), dlog)
    except ImportError as exc:
        dlog(f"library: folder watching unavailable ({exc})")

    def first_scan():
        try:
            library_rescan()
            if JOBS is not None:
                filled = LIBRARY.fill_links(JOBS.saved_links())
                if filled:
                    dlog(f"library: {filled} song(s) got the YouTube link they were downloaded from")
            if WATCHER is not None:
                WATCHER.start()
            if LIBRARY.counts()["unpaired"]:
                library_pair()
        except Exception as exc:  # the index is a convenience; never stop the server
            dlog(f"library: startup scan or pairing failed: {exc}\n{traceback.format_exc()}")
        while True:
            try:
                purge_expired()
            except Exception as exc:
                dlog(f"library: could not finish old deletes: {exc}\n{traceback.format_exc()}")
            try:
                if magpie_ibroadcast.load_token() is not None:
                    # Songs iBroadcast hadn't shown yet get paired once it does.
                    if LIBRARY.counts()["unpaired"]:
                        library_pair()
                    # Backups and renames that failed while iBroadcast was out of reach.
                    EDITOR.retry_waiting(("retry",))
                    if EDITOR.check_remote():
                        dlog(f"library: iBroadcast changed; sync counts {EDITOR.last_counts}")
            except Exception as exc:
                dlog(f"library: could not check iBroadcast for changes: {exc} {getattr(exc, 'detail', '')}")
            time.sleep(REMOTE_CHECK_SECONDS)

    Thread(target=first_scan, name="magpie-library-scan", daemon=True).start()


def index_stash(paths, folder, track_ids, backup_status="", backup_detail=("", ""), links=None):
    """A backup that didn't happen is kept on the song, so Magpie backs it up
    once iBroadcast is connected or reachable."""
    if LIBRARY is None or not paths:
        return
    try:
        # A stash into a folder inside a library folder belongs to that library folder.
        folder = library_folder_for(Path(folder), load_config()) or folder
        LIBRARY.add_files(paths, folder, track_ids, links)
        text, action = backup_detail if isinstance(backup_detail, tuple) else (backup_detail, "retry")
        if backup_status in ("failed", "no_login", "unconfirmed"):
            for path in paths:
                item = LIBRARY.find(path)
                if item is not None and item.get("pair_state") != "paired":
                    item["ib_state"] = "unverified" if backup_status == "unconfirmed" else "failed"
                    item["ib_message"] = text
                    item["ib_action"] = "connect_ibroadcast" if backup_status == "no_login" else (action or "retry")
                    item.store()
    except Exception as exc:
        dlog(f"library: could not index {paths}: {exc}")


# ---------------------------------------------------------------------------
# The activity list: library changes, queued and kept
# ---------------------------------------------------------------------------

ACTIVITY_SYNC_ACTIONS = ("send", "upload", "use_ibroadcast", "download")
LIBRARY_ERRORS = (magpie_library.EditError, magpie_ibroadcast.IBroadcastError, OSError)
FILE_TROUBLE = "Magpie couldn't change that file. It may be open in another app, or on a drive that isn't connected."


def move_song(song_id, folder_text):
    """A folder outside the library folders joins them first, so the song
    stays in the list. Raises EditError."""
    folder = _coerce_dir(folder_text, None)
    if folder is None or not folder.is_dir():
        raise magpie_library.EditError("That isn't a folder Magpie can use. Choose a folder.", "choose_folder")
    home = library_folder_for(folder, load_config())
    added = home is None
    if added:
        error = add_library_folder(str(folder))
        if error:
            raise magpie_library.EditError(error["error"], error["action"])
        home = folder
        dlog(f"folders: added {folder} for a move")
    result = EDITOR.move(song_id, folder, home)
    if added:
        Thread(target=library_rescan, name="magpie-library-rescan", daemon=True).start()
    return result


def _song_name(song_id):
    item = LIBRARY.get(song_id) if LIBRARY is not None else None
    return item.filepath.stem if item is not None else ""


def _ids(value):
    if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, int) for v in value):
        return None
    return list(value)


def queue_activity(body):
    """Returns (entry id, None) or (None, error reply)."""
    kind = body.get("kind")
    titles = body.get("track_names") if isinstance(body.get("track_names"), dict) else {}

    def track_name(tid):
        name = titles.get(str(tid))
        return name if isinstance(name, str) else ""

    lane = "library"
    if kind == "edit":
        song_id = body.get("id")
        if isinstance(song_id, bool) or not isinstance(song_id, int):
            return None, {"error": "id must be a song id"}
        request = {"id": song_id}
        if isinstance(body.get("title"), str):
            request.update({key: body.get(key) if isinstance(body.get(key), str) else ""
                            for key in ("title", "artist", "album")})
        if isinstance(body.get("folder"), str) and body["folder"]:
            request["folder"] = body["folder"]
        names, keys = [_song_name(song_id)], [f"s{song_id}"]
    elif kind == "move":
        ids = _ids(body.get("ids"))
        if not ids or not isinstance(body.get("folder"), str):
            return None, {"error": "a move needs ids and a folder"}
        request = {"ids": ids, "folder": body["folder"]}
        names, keys = [_song_name(i) for i in ids], [f"s{i}" for i in ids]
    elif kind == "delete":
        ids, tracks = _ids(body.get("ids") or []), _ids(body.get("tracks") or [])
        if ids is None or tracks is None or not (ids or tracks):
            return None, {"error": "a delete needs song ids or track ids"}
        request = {"ids": ids, "tracks": tracks}
        names = [_song_name(i) for i in ids] + [track_name(t) for t in tracks]
        keys = [f"s{i}" for i in ids] + [f"t{t}" for t in tracks]
    elif kind == "sync":
        action, ids = body.get("action"), _ids(body.get("ids"))
        if action not in ACTIVITY_SYNC_ACTIONS or not ids:
            return None, {"error": f"a sync needs ids and one of {ACTIVITY_SYNC_ACTIONS}"}
        request = {"action": action, "ids": ids}
        if action == "download":
            names, keys = [track_name(t) for t in ids], [f"t{t}" for t in ids]
        else:
            names, keys = [_song_name(i) for i in ids], [f"s{i}" for i in ids]
        if action == "upload":
            lane = "upload"
    else:
        return None, {"error": "kind must be edit, move, delete or sync"}
    entry_id = ACTIVITY.create(kind, request, names, keys, len(keys), lane)
    ACTIVITY_RUNNER.submit(entry_id)
    dlog(f"activity {entry_id}: queued {kind} {request}")
    return entry_id, None


def _failure(exc):
    """(message, action) for an error in library work."""
    if isinstance(exc, magpie_library.EditError):
        return str(exc), exc.action
    if isinstance(exc, magpie_ibroadcast.IBroadcastError):
        dlog(f"activity: {exc} ({exc.detail})")
        return str(exc), exc.action
    dlog(f"activity: {exc}\n{traceback.format_exc()}")
    return FILE_TROUBLE, "retry"


def _first_error(results):
    for outcome in results.values():
        if outcome.get("ok") is False or outcome.get("deleted") is False:
            return outcome.get("error") or "Something went wrong inside Magpie. Try again.", outcome.get("action") or "retry"
    return "", ""


def _ok_count(entry, results):
    merged = {**(entry["results"] or {}), **results}
    return sum(1 for r in merged.values() if r.get("ok") or r.get("deleted"))


def run_edit(entry, request, report):
    undo = dict(entry["undo"] or {})
    key = f"s{request['id']}"
    try:
        song = None
        if "title" in request:
            result = EDITOR.edit(request["id"], request["title"], request["artist"], request["album"])
            undo.setdefault("previous", result["previous"])
            song = result["song"]
        if request.get("folder"):
            moved = move_song(request["id"], request["folder"])
            if moved["previous_folder"] != str(Path(moved["song"]["path"]).parent):
                undo.setdefault("previous_folder", moved["previous_folder"])
            song = moved["song"]
    except LIBRARY_ERRORS as exc:
        error, action = _failure(exc)
        if undo and song:
            undo["path"] = song["path"]
        return {"results": {key: {"ok": False, "error": error, "action": action}}, "undo": undo or None,
                "error": error, "action": action}
    if undo:
        undo["path"] = song["path"]
    return {"results": {key: {"ok": True, "song": song}}, "undo": undo or None}


def run_move(entry, request, report):
    undo, results = list(entry["undo"] or []), {}
    for song_id in request["ids"]:
        key = f"s{song_id}"
        try:
            moved = move_song(song_id, request["folder"])
            if moved["previous_folder"] != str(Path(moved["song"]["path"]).parent):
                undo.append({"id": song_id, "folder": moved["previous_folder"], "path": moved["song"]["path"]})
            results[key] = {"ok": True}
        except LIBRARY_ERRORS as exc:
            error, action = _failure(exc)
            results[key] = {"ok": False, "error": error, "action": action}
        report(done=_ok_count(entry, results), undo=undo)
    error, action = _first_error(results)
    return {"results": results, "undo": undo or None, "error": error, "action": action}


def run_delete(entry, request, report):
    records, results = list(entry["undo"] or []), {}

    def held(record):
        for old in records:
            if record.get("song_id") and old.get("song_id") == record["song_id"]:
                old.update({k: v for k, v in record.items() if k != "held" or v})
                break
        else:
            records.append(record)
        report(undo=records)

    error = action = ""
    try:
        if request["ids"]:
            for song_id, outcome in EDITOR.delete(request["ids"], on_held=held).items():
                results[f"s{song_id}"] = {k: v for k, v in outcome.items() if k != "record"}
        if request["tracks"]:
            for tid, outcome in EDITOR.delete_remote_tracks(request["tracks"]).items():
                results[f"t{tid}"] = {k: v for k, v in outcome.items() if k != "record"}
                if outcome["deleted"]:
                    records.append(outcome["record"])
    except LIBRARY_ERRORS as exc:
        error, action = _failure(exc)
    if not error:
        error, action = _first_error(results)
    undoable = any(EDITOR.undoable(r) for r in records)
    return {"results": results, "undo": records if undoable else None, "error": error, "action": action}


def run_sync(entry, request, report):
    action, ids = request["action"], request["ids"]
    try:
        outcomes = EDITOR.upload_now(ids) if action == "upload" else EDITOR.apply(action, ids)
    except LIBRARY_ERRORS as exc:
        error, fix = _failure(exc)
        return {"results": {}, "error": error, "action": fix}
    prefix = "t" if action == "download" else "s"
    results = {f"{prefix}{key}": outcome for key, outcome in outcomes.items()}
    error, fix = _first_error(results)
    return {"results": results, "error": error, "action": fix}


def run_activity(entry, report):
    if EDITOR is None:
        return {"error": magpie_library.UNAVAILABLE, "action": "none", "undo": entry["undo"]}
    run = {"edit": run_edit, "move": run_move, "delete": run_delete, "sync": run_sync}[entry["kind"]]
    return run(entry, entry["request"], report)


def _still_where(song_id, path):
    """Raises EditError when the song isn't where the change left it, so an
    Undo never acts on a song changed since, or on another one."""
    item = LIBRARY.get(song_id)
    if path and (item is None or str(item.filepath) != path):
        raise magpie_library.EditError("This song has changed since, so Magpie left it as it is.", "none")


def undo_activity(entry):
    if EDITOR is None:
        return {"error": magpie_library.UNAVAILABLE, "action": "none"}
    kind, undo = entry["kind"], entry["undo"]
    try:
        if kind == "edit":
            song_id = entry["request"]["id"]
            _still_where(song_id, undo.get("path"))
            if undo.get("previous_folder"):
                moved = move_song(song_id, undo["previous_folder"])
                undo["path"] = moved["song"]["path"]
                undo.pop("previous_folder")
                ACTIVITY.update(entry["id"], undo=undo)
            if undo.get("previous"):
                previous = undo["previous"]
                EDITOR.edit(song_id, previous["title"], previous["artist"], previous["album"])
        elif kind == "move":
            for step in reversed(undo):
                if step.get("undone"):
                    continue
                _still_where(step["id"], step.get("path"))
                move_song(step["id"], step["folder"])
                step["undone"] = True
                ACTIVITY.update(entry["id"], undo=undo)
        elif kind == "delete":
            outcomes = EDITOR.restore(undo)
            for n, outcome in outcomes.items():
                if outcome.get("ok"):
                    undo[n]["restored"] = True
            ACTIVITY.update(entry["id"], undo=undo)
            error, action = _first_error(outcomes)
            if error:
                return {"error": error, "action": action}
    except LIBRARY_ERRORS as exc:
        error, action = _failure(exc)
        return {"error": error, "action": action}
    return {}


def download_entry(job):
    """A stash, as the activity list shows it."""
    message = job["message"]
    failed = job["state"] == magpie_jobs.FAILED
    counted = job["playlist"] and message.get("phase") == "playlist_item"
    return {"id": "j" + job["id"], "kind": "download", "names": [job["name"] or job["url"]], "keys": ["j" + job["id"]],
            "total": message.get("total") or 1 if counted else 1,
            "done": message.get("current") or 0 if counted else int(job["state"] == magpie_jobs.DONE),
            "state": job["state"], "error": message.get("error", "") if failed else "",
            "action": message.get("action", "") if failed else "", "results": {}, "sync_action": "", "undo": "",
            "job": job, "created_at": job["created_at"], "updated_at": job["updated_at"]}


def activity_view():
    entries = [magpie_activity.ActivityStore.public(e) for e in ACTIVITY.recent()]
    entries += [download_entry(job) for job in JOBS.since(magpie_activity.KEEP_SECONDS)]
    entries.sort(key=lambda e: e["created_at"], reverse=True)
    return {"entries": entries[:300]}


def retry_activity(entry):
    """Run a failed entry again for what failed, or its failed Undo."""
    if entry["undo_state"] == magpie_activity.FAILED:
        ACTIVITY_RUNNER.submit(entry["id"], undo=True)
        return True
    if entry["state"] != magpie_activity.FAILED:
        return False
    failed = [key for key, r in (entry["results"] or {}).items() if r.get("ok") is False or r.get("deleted") is False]
    request = dict(entry["request"])
    if failed and entry["kind"] in ("move", "sync"):
        request["ids"] = [int(key[1:]) for key in failed]
    elif failed and entry["kind"] == "delete":
        request["ids"] = [int(key[1:]) for key in failed if key[0] == "s"]
        request["tracks"] = [int(key[1:]) for key in failed if key[0] == "t"]
    ACTIVITY.update(entry["id"], request=request, error="", action="")
    ACTIVITY_RUNNER.submit(entry["id"])
    return True


def ensure_config_file():
    """Write CONFIG_PATH with the current defaults if it does not exist yet, so
    there is always a file to edit. Never overwrites an existing config."""
    if CONFIG_PATH.exists():
        return
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({
                "audio_dir": str(DEFAULT_AUDIO_DIR),
                "video_dir": str(DEFAULT_VIDEO_DIR),
                "ibroadcast_upload": DEFAULT_IBROADCAST_UPLOAD,
                "youtube_player_client": DEFAULT_YT_PLAYER_CLIENT,
            }, f, indent=2)
            f.write("\n")
        dlog(f"wrote default config to {CONFIG_PATH}")
    except OSError as exc:
        dlog(f"could not write default config to {CONFIG_PATH}: {exc}")


# ---------------------------------------------------------------------------
# Tagging and backup
# ---------------------------------------------------------------------------

BACKUP_SUFFIXES = {
    "confirmed": " · backed up to iBroadcast",
    "skipped": " · already in iBroadcast",
    "unconfirmed": " · waiting for iBroadcast to show it",
    "failed": " · not backed up yet",
    "no_login": " · not backed up",
    "off": "",
}

# Backup outcomes where the local file is fine but iBroadcast does not have
# it. The button shows these as a warning, with the detail on hover, instead
# of a plain ✅ — a check mark means the track is in the library.
BACKUP_WARNINGS = ("unconfirmed", "failed", "no_login")


def write_record(path, fields, ffmpeg, link=""):
    """link, the YouTube video, goes into the Comment tag."""
    tags = {key: fields[key] for key in ("title", "artist", "album") if fields.get(key)}
    if fields.get("track"):
        tags["track"] = fields["track"]
    if link:
        tags["comment"] = link
    if not tags:
        return
    try:
        ok = magpie_tags.set_tags(path, tags, ffmpeg)
    except (OSError, subprocess.SubprocessError) as exc:
        ok = False
        dlog(f"could not run ffmpeg to tag {Path(path).name}: {exc}")
    if ok:
        dlog(f"tagged {Path(path).name}: {tags}")
    else:
        dlog(f"could not tag {Path(path).name} with {tags}")


def run_backup(paths, enabled, is_audio, send_progress, track_ids=None):
    """Back up finished files to iBroadcast and wait until it lists them.

    Returns (message_suffix, status, detail). Video is never sent, so it adds
    nothing; audio always says where it stands in iBroadcast, including when
    backup is switched off. track_ids, when given, receives the iBroadcast
    track id of each file the library lists."""
    if not is_audio:
        return "", "video", ""
    if not enabled:
        return BACKUP_SUFFIXES["off"], "off", ""
    send_progress({"type": "progress", "phase": "backing_up"})

    def on_progress(phase, done, total):
        send_progress({"type": "progress", "phase": phase,
                       "current": done, "total": total})

    status, detail, action = magpie_ibroadcast.backup(paths, dlog, on_progress, track_ids=track_ids)
    dlog(f"ibroadcast backup: {status} — {detail}")
    return BACKUP_SUFFIXES.get(status, ""), status, (detail, action)


def attach_backup_error(done, status, detail):
    if status in BACKUP_WARNINGS:
        text, action = detail if isinstance(detail, tuple) else (detail, "retry")
        done["backup_status"] = status
        done["backup_error"] = text or "iBroadcast doesn't have this song yet."
        done["backup_action"] = action
    return done


# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------

MEDIA_SUFFIXES = (".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus",
                  ".mp4", ".mkv", ".webm", ".mov")

# Names Windows reserves for devices, with or without an extension.
WINDOWS_RESERVED = ({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
                    | {f"COM{d}" for d in "123456789¹²³"}
                    | {f"LPT{d}" for d in "123456789¹²³"})


def sanitize(name: str) -> str:
    """Clean a user-supplied filename into one that is valid on macOS,
    Windows and Linux alike, so a library can move between them.

    A trailing media extension is dropped. yt-dlp appends the real extension
    itself, so "Song.mp3" would otherwise be saved as
    "Song.mp3.m4a" — a name that lies about the contents."""
    bad = '/\\:*?"<>|'
    cleaned = "".join(c for c in name if c not in bad and ord(c) >= 32).strip()
    # Repeat: "Song.mp3.m4a" must not become "Song.mp3" and then "Song.mp3.mp3".
    # Each pass removes at least one character, so this always terminates.
    stripping = True
    while stripping:
        stripping = False
        lower = cleaned.lower()
        for suffix in MEDIA_SUFFIXES:
            if lower.endswith(suffix) and len(cleaned) > len(suffix):
                cleaned = cleaned[:-len(suffix)].strip()
                stripping = True
                break
    # Windows drops trailing dots and spaces, and refuses device names.
    cleaned = cleaned[:MAX_NAME].rstrip(". ")
    if cleaned.split(".")[0].rstrip(" ").upper() in WINDOWS_RESERVED:
        cleaned = "_" + cleaned
    return cleaned or "audio"


QUARANTINE_ATTR = "com.apple.quarantine"


def strip_quarantine(path):
    """On macOS, clear the Gatekeeper quarantine flag from a finished download.

    macOS can attribute a download to the browser that triggered it, and
    Music.app refuses to open media still carrying the flag. Only that one
    attribute is removed, so Finder tags survive. Other systems have no such
    flag."""
    if sys.platform != "darwin":
        return
    try:
        # Returns non-zero when the attribute is not set; that is not an error.
        subprocess.run(
            ["/usr/bin/xattr", "-d", QUARANTINE_ATTR, str(path)],
            check=False, capture_output=True, timeout=10,
        )
    except Exception as exc:
        dlog(f"could not clear quarantine on {path}: {exc}")


# ---------------------------------------------------------------------------
# The bundled tools
# ---------------------------------------------------------------------------

_TOOLS_LOCK = Lock()


def get_tools(send_progress):
    """{"yt-dlp": argv prefix, "ffmpeg": path, "ffprobe": path, "deno": path},
    installing any missing tool first. Raises magpie_tools.ToolError."""
    with _TOOLS_LOCK:
        if magpie_tools.missing():
            def on_progress(tool, n, total):
                send_progress({"type": "progress", "phase": "installing",
                               "current": n, "total": total})
            magpie_tools.install(log=dlog, progress=on_progress)
    paths = magpie_tools.tool_paths()
    return {"yt-dlp": [str(paths["yt-dlp"])], "ffmpeg": str(paths["ffmpeg"]),
            "ffprobe": str(paths["ffprobe"]), "deno": str(paths["deno"])}


def popen_kwargs():
    """Text pipes in UTF-8 on every OS, and no console window on Windows.

    yt-dlp otherwise writes in the console code page on Windows, which mangles
    any character outside it in titles and error messages."""
    kwargs = {"encoding": "utf-8", "errors": "replace",
              "env": dict(os.environ, PYTHONIOENCODING="utf-8")}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def yt_dlp_base(tools, config):
    """The arguments every yt-dlp call shares: no config file or self-update
    can change behaviour, output is UTF-8, and the bundled deno and ffmpeg are
    the ones used."""
    return [*tools["yt-dlp"], "--ignore-config", "--no-update", "--encoding", "utf-8",
            "--no-js-runtimes", "--js-runtimes", f"deno:{tools['deno']}",
            "--ffmpeg-location", tools["ffmpeg"],
            *player_client_args(config["youtube_player_client"])]


def download_argv(tools, config, url, output_template, is_audio, extra=()):
    format_args = ["-x", "--audio-format", "mp3"] if is_audio else ["--merge-output-format", "mp4"]
    if not is_audio and config["video_max_height"]:
        format_args += ["-S", f"res:{config['video_max_height']}"]
    return [*yt_dlp_base(tools, config),
            "--newline", "--progress",
            "--progress-template", DOWNLOAD_TEMPLATE,
            "--progress-template", POSTPROCESS_TEMPLATE,
            "--print", FILE_TEMPLATE,
            *format_args, "--no-playlist", "--force-overwrites", *extra,
            "-o", output_template, "--", url]


def run_download(argv, on_progress):
    """Run one yt-dlp download, passing its progress to on_progress.

    Returns (exit code, [paths yt-dlp wrote], [last non-JSON output lines])."""
    dlog(f"running: {argv}")
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            bufsize=1, **popen_kwargs())
    files, tail = [], []
    last_percent = -1
    for raw in proc.stdout:
        line = raw.rstrip("\r\n")
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if not isinstance(event, dict) or "kind" not in event:
            tail.append(line)
            del tail[:-80]
            dlog(f"yt-dlp> {line}")
            continue
        progress = event.get("progress") or {}
        if event["kind"] == "file" and event.get("path"):
            files.append(Path(event["path"]))
        elif event["kind"] == "download" and progress.get("status") == "downloading":
            percent = progress.get("_percent")
            if isinstance(percent, (int, float)) and int(percent) != last_percent:
                last_percent = int(percent)
                on_progress({"type": "progress", "phase": "downloading", "percent": percent})
        elif event["kind"] == "postprocess" and progress.get("status") == "started":
            phase = POSTPROCESS_PHASES.get(progress.get("postprocessor"))
            if phase:
                on_progress({"type": "progress", "phase": phase})
    proc.wait()
    dlog(f"yt-dlp exited with code {proc.returncode}; wrote {[str(f) for f in files]}")
    return proc.returncode, files, tail


def log_failure(code, tail, argv):
    text = "\n".join(tail[-12:]) if tail else f"exit code {code}"
    dlog(f"download failed (exit {code}):\n{text}\n[ran: {shlex.join(argv)}]")


# ---------------------------------------------------------------------------
# NDJSON helpers
# ---------------------------------------------------------------------------

def ndjson_line(data_dict):
    return json.dumps(data_dict) + "\n"


# ---------------------------------------------------------------------------
# HTTP Request Handler
# ---------------------------------------------------------------------------

class MagpieHandler(BaseHTTPRequestHandler):
    server_version = f"Magpie/{VERSION}"
    # HTTP/1.1 so /jobs/<id>/events can stream with chunked transfer
    # encoding. All non-stream responses send Content-Length, so keep-alive
    # stays well-framed.
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        dlog(f"HTTP {format % args}")

    def _get_client_ip(self):
        return self.client_address[0]

    def _is_loopback(self):
        ip = self._get_client_ip()
        return ip in ("127.0.0.1", "::1")

    def _set_cors_headers(self):
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Max-Age", "86400")

    def _check_auth(self):
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {AUTH_TOKEN}":
            return True
        return False

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._set_cors_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._set_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        parts = path.strip("/").split("/")
        if path == "/health":
            self._handle_health()
        elif path == "/token":
            self._handle_token()
        elif path == "/magpie.user.js":
            self._serve_script(USERSCRIPT_PATH)
        elif path == "/stash_form.js":
            self._serve_script(STASH_FORM_PATH)
        elif path == "/folders":
            self._handle_folders_get()
        elif path == "/library":
            self._handle_library_get()
        elif path == "/library/waveforms":
            self._handle_library_waveforms()
        elif path == "/library/sync":
            self._handle_library_sync()
        elif path == "/activity":
            if not self._check_auth():
                self._send_json(401, {"error": "unauthorized"})
            elif ACTIVITY is None:
                self._send_json(200, {"entries": []})
            else:
                self._send_json(200, activity_view())
        elif path == "/ibroadcast":
            if self._check_auth():
                self._send_json(200, CONNECTION.view())
            else:
                self._send_json(401, {"error": "unauthorized"})
        elif path == "/settings":
            if self._check_auth():
                self._send_json(200, settings_view())
            else:
                self._send_json(401, {"error": "unauthorized"})
        elif parts[0] == "jobs":
            self._handle_jobs_get(parts)
        else:
            self._send_json(404, {"error": "not found"})

    def _serve_script(self, script_path):
        """No auth: Tampermonkey's updater sends no headers we control, and the
        listener is loopback-only anyway."""
        try:
            body = script_path.read_bytes()
        except OSError as exc:
            dlog(f"cannot read {script_path}: {exc}")
            page = "Magpie couldn't add the Stash buttons. Reinstall Magpie, then try again.".encode()
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        self.send_response(200)
        # Tampermonkey requires this content type to treat the response as a
        # script rather than offering it as a download.
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path == "/jobs":
            self._handle_create_job()
        elif self.path in ("/folders", "/folders/remove", "/folders/default"):
            self._handle_folders_post(self.path)
        elif self.path == "/library/pair":
            self._handle_library_pair()
        elif self.path in ("/library/edit", "/library/move", "/library/delete", "/library/sync/apply"):
            self._handle_library_edit(self.path)
        elif self.path in ("/activity", "/activity/undo", "/activity/retry"):
            self._handle_activity_post(self.path)
        elif self.path == "/ibroadcast/connect":
            if self._json_body() is not None:
                self._send_json(200, CONNECTION.start())
        elif self.path == "/link/title":
            body = self._json_body()
            if body is not None:
                url = body.get("url")
                if not isinstance(url, str) or not url.strip():
                    self._send_json(400, {"error": "missing url"})
                else:
                    self._send_json(200, {"title": link_title(url.strip()), "playlist": is_playlist_link(url)})
        elif self.path == "/link/details":
            body = self._json_body()
            if body is not None:
                url = body.get("url")
                if not isinstance(url, str) or not url.strip():
                    self._send_json(400, {"error": "missing url"})
                else:
                    self._send_json(200, link_details(url.strip()))
        elif self.path == "/stash/preview":
            body = self._json_body()
            if body is not None:
                view = stash_preview(body)
                self._send_json(400 if "error" in view else 200, view)
        elif self.path == "/choose-folder":
            if self._json_body() is not None:
                try:
                    self._send_json(200, {"path": choose_folder_dialog()})
                except (OSError, subprocess.TimeoutExpired) as exc:
                    dlog(f"choose folder: {exc}")
                    self._send_json(501, user_error("Choose the folder in the Magpie app.", "none"))
        elif self.path == "/library/backup":
            body = self._json_body()
            if body is not None:
                if EDITOR is None:
                    self._send_json(503, user_error(magpie_library.UNAVAILABLE, "none"))
                else:
                    try:
                        EDITOR.back_up(body.get("path") or "")
                        self._send_json(200, {"started": True})
                    except magpie_library.EditError as exc:
                        self._send_json(400, user_error(str(exc), exc.action))
        elif self.path == "/ibroadcast/disconnect":
            if self._json_body() is not None:
                magpie_ibroadcast.forget_token()
                CONNECTION.reset()
                dlog("ibroadcast: disconnected from the app")
                self._send_json(200, CONNECTION.view())
        elif self.path == "/settings":
            body = self._json_body()
            if body is not None:
                self._send_json(200, save_settings(body))
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_library_edit(self, path):
        """POST /library/edit {id, title, artist, album}, /library/move {id, folder},
        /library/delete {ids}, and /library/sync/apply {action, ids}."""
        body = self._json_body()
        if body is None:
            return
        if EDITOR is None:
            self._send_json(503, user_error(magpie_library.UNAVAILABLE, "restart"))
            return
        try:
            if path == "/library/edit":
                result = EDITOR.edit(body.get("id"), body.get("title"), body.get("artist"), body.get("album"))
            elif path == "/library/move":
                result = self._move_song(body)
                if result is None:
                    return
            elif path == "/library/delete":
                ids = body.get("ids")
                if not isinstance(ids, list) or not ids:
                    self._send_json(400, {"error": "ids must be a list of song ids"})
                    return
                result = {"results": EDITOR.delete(ids)}
            else:
                ids = body.get("ids")
                if not isinstance(ids, list) or not ids:
                    self._send_json(400, {"error": "ids must be a non-empty list"})
                    return
                result = {"results": EDITOR.apply(body.get("action"), ids)}
        except magpie_library.EditError as exc:
            self._send_json(400, user_error(str(exc), exc.action))
            return
        except magpie_ibroadcast.IBroadcastError as exc:
            dlog(f"library: {path}: {exc} ({exc.detail})")
            self._send_json(502, user_error(str(exc), exc.action))
            return
        except OSError as exc:
            dlog(f"library: {path}: {exc}\n{traceback.format_exc()}")
            self._send_json(500, user_error("Magpie couldn't change that file. It may be open in another "
                                            "app, or on a drive that isn't connected.", "retry"))
            return
        dlog(f"library: {path} {body} -> ok")
        self._send_json(200, result)

    def _move_song(self, body):
        """Returns the result, or None once an error response is sent."""
        try:
            return move_song(body.get("id"), body.get("folder"))
        except magpie_library.EditError as exc:
            self._send_json(400, user_error(str(exc), exc.action))
            return None

    def _handle_activity_post(self, path):
        body = self._json_body()
        if body is None:
            return
        if ACTIVITY is None or EDITOR is None:
            self._send_json(503, user_error(magpie_library.UNAVAILABLE, "none"))
            return
        if path == "/activity":
            entry_id, error = queue_activity(body)
            if error:
                self._send_json(400, error)
                return
            if body.get("wait"):
                self._send_json(200, magpie_activity.ActivityStore.public(ACTIVITY.wait(entry_id, 60)))
            else:
                self._send_json(202, magpie_activity.ActivityStore.public(ACTIVITY.get(entry_id)))
            return
        entry = ACTIVITY.get(body["id"]) if isinstance(body.get("id"), str) else (
            ACTIVITY.newest_undoable() if path == "/activity/undo" else None)
        if path == "/activity/undo":
            if entry is None or entry["undo_state"] not in ("ready", magpie_activity.FAILED):
                self._send_json(400, user_error("There's nothing to undo.", "none"))
                return
            ACTIVITY_RUNNER.submit(entry["id"], undo=True)
            if body.get("wait"):
                entry = ACTIVITY.wait(entry["id"], 60, field="undo_state")
                self._send_json(200, magpie_activity.ActivityStore.public(entry))
            else:
                self._send_json(202, magpie_activity.ActivityStore.public(ACTIVITY.get(entry["id"])))
            return
        if entry is None or not retry_activity(entry):
            self._send_json(400, user_error("There's nothing to try again.", "refresh"))
            return
        self._send_json(202, magpie_activity.ActivityStore.public(ACTIVITY.get(entry["id"])))

    def _handle_library_waveforms(self):
        """Every song's waveform read so far ({id: "12,40,…"}), and how many
        songs are still waiting for theirs."""
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return
        if LIBRARY is None or WAVEFORMS is None:
            self._send_json(200, {"waveforms": {}, "pending": 0})
            return
        self._send_json(200, {"waveforms": LIBRARY.waveforms(), "pending": WAVEFORMS.pending()})

    def _handle_library_get(self):
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return
        if LIBRARY is None:
            self._send_json(200, {"available": False, "reason": magpie_library.UNAVAILABLE,
                                  "songs": [], "counts": {}})
            return
        self._send_json(200, {"available": True, "scanning": LIBRARY.scanning,
                              "ibroadcast": CONNECTION.view()["account"],
                              "counts": LIBRARY.counts(), "songs": LIBRARY.songs(),
                              "sync_counts": EDITOR.last_counts if EDITOR else {}})

    def _handle_library_sync(self):
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return
        if EDITOR is None:
            self._send_json(503, user_error(magpie_library.UNAVAILABLE, "restart"))
            return
        try:
            if LIBRARY.counts()["unpaired"]:
                library_pair()
            self._send_json(200, EDITOR.sync_view())
        except magpie_ibroadcast.IBroadcastError as exc:
            dlog(f"library: sync: {exc} ({exc.detail})")
            self._send_json(502, user_error(str(exc), exc.action))

    def _handle_library_pair(self):
        if self._json_body() is None:
            return
        if LIBRARY is None:
            self._send_json(503, user_error(magpie_library.UNAVAILABLE, "restart"))
            return
        try:
            counts = library_pair()
        except magpie_ibroadcast.IBroadcastError as exc:
            self._send_json(502, user_error(str(exc), exc.action))
            return
        self._send_json(200, {"counts": counts})

    def _json_body(self):
        """Authenticate and parse a JSON object body. Returns it, or None once
        an error response is sent."""
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return None
        content_length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(content_length).decode("utf-8")) if content_length else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self._send_json(400, {"error": "body must be a JSON object"})
            return None
        return body

    def _handle_folders_get(self):
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return
        self._send_json(200, folders_view(load_config()))

    def _handle_folders_post(self, path):
        body = self._json_body()
        if body is None:
            return
        if path == "/folders":
            error = add_library_folder(body.get("path"))
        elif path == "/folders/remove":
            error = remove_library_folder(body.get("path"))
        else:
            error = set_default_folder(body.get("kind"), body.get("path"))
        if error:
            self._send_json(400, error)
            return
        dlog(f"folders: {path} {body}")
        if LIBRARY is not None:
            Thread(target=library_rescan, name="magpie-library-rescan", daemon=True).start()
        self._send_json(200, folders_view(load_config()))

    def _handle_health(self):
        self._send_json(200, {"ok": True})

    def _handle_token(self):
        if not self._is_loopback():
            self._send_json(403, {"error": "token endpoint is only available from localhost"})
            return
        self._send_json(200, {"token": AUTH_TOKEN})

    def _read_stash_request(self):
        """Returns the new job's id, or None once an error response is sent."""
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return None

        content_length = int(self.headers.get("Content-Length", 0))
        if content_length == 0:
            self._send_json(400, {"error": "empty body"})
            return None

        try:
            raw = self.rfile.read(content_length)
            body = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            dlog(f"bad request body: {exc}")
            self._send_json(400, {"error": "invalid JSON"})
            return None

        url = body.get("url")
        format = body.get("format", "mp3")
        if format not in ("mp3", "mp4"):
            self._send_json(400, {"error": "format must be mp3 or mp4"})
            return None
        playlist = bool(body.get("playlist", False))

        if not url:
            self._send_json(400, {"error": "missing url"})
            return None

        config = load_config()
        folder = None
        if body.get("folder"):
            base, error = stash_base(body.get("folder"), format, config)
            if error:
                self._send_json(400, error)
                return None
            # A folder picked outside the library folders joins them, so its
            # songs show in the library.
            if library_folder_for(base, config) is None:
                error = add_library_folder(str(base))
                if error:
                    self._send_json(400, error)
                    return None
                dlog(f"folders: added {base} for a stash")
                if LIBRARY is not None:
                    Thread(target=library_rescan, name="magpie-library-rescan", daemon=True).start()
            folder = str(base)

        plan = None
        name = ""
        if isinstance(body.get("record"), dict):
            record = clean_record(body["record"])
            entries = clean_entries(body.get("entries")) if playlist and isinstance(body.get("entries"), list) else None
            base, _ = stash_base(folder, format, config)
            dest, files = plan_stash(record, entries, format, base, config)
            plan = {"fields": record, "entries": entries, "dest": str(dest),
                    "files": [{"name": n, "fields": f} for n, f in files]}
            name = record["album"] if playlist else files[0][0]
        else:
            raw_name = body.get("name")
            name = sanitize(raw_name) if isinstance(raw_name, str) and raw_name.strip() else ""

        dlog(f"stash request: url={url} name={name} format={format} playlist={playlist} folder={folder} plan={plan}")
        job_id = JOBS.create(url, name, format, playlist, folder, plan)
        RUNNER.submit(job_id)
        dlog(f"job {job_id}: queued")
        return job_id

    def _handle_create_job(self):
        """Queue a download and answer straight away."""
        job_id = self._read_stash_request()
        if job_id:
            self._send_json(202, JOBS.get(job_id))

    def _handle_jobs_get(self, parts):
        if not self._check_auth():
            self._send_json(401, {"error": "unauthorized"})
            return
        if len(parts) == 1:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            url = (query.get("url") or [""])[0]
            if not url:
                self._send_json(400, {"error": "missing url"})
                return
            mark_stash_buttons_seen()
            self._send_json(200, JOBS.newest_for(url))
            return
        if parts[1:] == ["recent"]:
            self._send_json(200, {"jobs": JOBS.recent()})
            return
        job = JOBS.get(parts[1])
        if job is None:
            self._send_json(404, {"error": "no such job"})
        elif len(parts) == 2:
            self._send_json(200, job)
        elif len(parts) == 3 and parts[2] == "events":
            self._stream_job(parts[1])
        else:
            self._send_json(404, {"error": "not found"})

    def _stream_job(self, job_id):
        """Stream a job's messages as NDJSON until its done message.

        A watcher leaving early only ends the stream; the job carries on."""
        # Chunked transfer encoding lets the browser hand each NDJSON line to
        # GM_xmlhttpRequest's onprogress as it arrives instead of buffering the
        # whole body until the socket closes, and the terminating 0-length
        # chunk gives an explicit end-of-stream.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self._set_cors_headers()
        self.end_headers()
        try:
            for msg in JOBS.follow(job_id):
                payload = ndjson_line(msg).encode("utf-8")
                # Chunked framing: <hex length> CRLF <payload> CRLF.
                self.wfile.write(b"%X\r\n%s\r\n" % (len(payload), payload))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            dlog(f"job {job_id}: watcher left ({exc}); the job carries on")


class MagpieHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse DNS lookup http.server does
    while binding, which can stall for about 35 seconds on macOS 15 and later.
    On Windows the port is bound exclusively: SO_REUSEADDR there lets another
    process bind the same port and steal requests."""

    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


# ---------------------------------------------------------------------------
# The stash itself — run by a job worker, never by a request handler
# ---------------------------------------------------------------------------

def place_label(dest, config):
    home = library_folder_for(dest, config)
    if home is None or home == dest:
        return folder_label(dest)
    return " › ".join([folder_label(home), *dest.relative_to(home).parts])


def resolve_plan(job, config):
    """Returns None when a playlist can't be read."""
    base, _ = stash_base(job.get("folder"), job["format"], config)
    name = job.get("name") or ""
    if job["playlist"]:
        try:
            tools = get_tools(lambda msg: None)
            items, playlist_title = playlist_entries(tools, config, job["url"])
        except (magpie_tools.ToolError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            dlog(f"playlist could not be read: {exc}")
            return None
        record = clean_record({"album": name or playlist_title})
        entries = [{"url": u, "title": clean_record({"title": t})["title"], "track": n}
                   for n, (u, t) in enumerate(items, start=1)]
        dest, files = plan_stash(record, entries, job["format"], base, config)
        if name:
            dest = base / name
        return {"fields": record, "entries": entries, "dest": str(dest),
                "files": [{"name": n, "fields": f} for n, f in files]}
    details = link_details(job["url"])
    record = clean_record(dict(details, title=name) if name else details)
    dest, files = plan_stash(record, None, job["format"], base, config)
    if name:
        files = [(name, record)]
    return {"fields": record, "entries": None, "dest": str(dest),
            "files": [{"name": n, "fields": f} for n, f in files]}


def run_stash(job, send_progress):
    """Every path ends by sending exactly one {"type": "done"} message."""
    url, format = job["url"], job["format"]
    is_audio = format == "mp3"

    send_progress({"type": "progress", "phase": "starting", "percent": 0})
    try:
        tools = get_tools(send_progress)
    except (magpie_tools.ToolError, OSError) as exc:
        dlog(f"tools unavailable: {exc}\n{traceback.format_exc()}")
        send_progress({"type": "done", "ok": False, "error": TOOLS_FAILED, "action": "retry"})
        return

    config = load_config()
    plan = job.get("record")
    if plan is None:
        if job["playlist"]:
            send_progress({"type": "progress", "phase": "loading"})
        plan = resolve_plan(job, config)
        if plan is None:
            send_progress({"type": "done", "ok": False, "action": "retry",
                           "error": "Magpie couldn't read this playlist. It may be private or deleted."})
            return
        if JOBS is not None and job.get("id"):
            JOBS.set_record(job["id"], plan)
            JOBS.set_name(job["id"], (plan["fields"]["album"] or "Playlist") if job["playlist"]
                          else plan["files"][0]["name"])
    dest_dir = Path(plan["dest"])
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        dlog(f"cannot use folder {dest_dir}: {exc}")
        send_progress({"type": "done", "ok": False, "action": "choose_folder",
                       "error": f"Magpie can't save into “{folder_label(dest_dir)}”. It may be read-only, "
                                "or on a drive that isn't connected. Choose another folder in Magpie."})
        return
    if job["playlist"]:
        download_playlist_parallel(plan, is_audio, dest_dir, tools, send_progress, config)
        return

    name, fields = plan["files"][0]["name"], dict(plan["files"][0]["fields"])
    if name:
        argv = download_argv(tools, config, url, str(dest_dir / f"{name}.%(ext)s"), is_audio)
    else:
        argv = download_argv(tools, config, url, str(dest_dir / "%(title)s.%(ext)s"), is_audio,
                             extra=("--trim-filenames", str(MAX_NAME), "--windows-filenames"))
    try:
        code, produced, tail = run_download(argv, send_progress)
    except OSError as exc:
        dlog(f"could not start yt-dlp: {exc}\n{traceback.format_exc()}")
        send_progress({"type": "done", "ok": False, "error": START_FAILED, "action": "retry"})
        return

    if code != 0:
        log_failure(code, tail, argv)
        send_progress({"type": "done", "ok": False, "error": YOUTUBE_REFUSED, "action": "retry"})
        return
    for p in produced:
        strip_quarantine(p)
    if not name and produced:
        name = produced[-1].stem
        fields["title"] = fields["title"] or name
        if JOBS is not None and job.get("id"):
            JOBS.set_name(job["id"], name)
    link = magpie_library.youtube_link(url)
    for p in produced:
        write_record(p, fields if is_audio else {}, tools["ffmpeg"], link)
    track_ids = {}
    suffix, backup_status, backup_detail = run_backup(
        produced, config["ibroadcast_upload"], is_audio, send_progress, track_ids)
    index_stash(produced, dest_dir, track_ids, backup_status, backup_detail, {str(p): link for p in produced})
    path = str(produced[-1]) if produced else str(dest_dir / f"{name}.{format}")
    send_progress(attach_backup_error(
        {"type": "done", "ok": True, "path": path,
         "message": f"Saved to {place_label(dest_dir, config)}{suffix}"},
        backup_status, backup_detail))


def is_playlist_link(url):
    """A link to a playlist itself, not to one video in it."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    return bool(query.get("list")) and not query.get("v")


YOUTUBE_HOSTS = magpie_library.YOUTUBE_HOSTS
OEMBED_URL = "https://www.youtube.com/oembed"


def oembed_title(url):
    """YouTube's own answer for a link's title, from its oEmbed endpoint,
    which takes a fraction of a second; "" when it has none."""
    if (urllib.parse.urlsplit(url).hostname or "") not in YOUTUBE_HOSTS:
        return ""
    query = urllib.parse.urlencode({"url": url, "format": "json"})
    try:
        with urllib.request.urlopen(f"{OEMBED_URL}?{query}", timeout=5) as response:
            data = json.load(response)
    except (OSError, ValueError) as exc:
        dlog(f"title: oEmbed had none for {url}: {exc}")
        return ""
    title = data.get("title") if isinstance(data, dict) else None
    return title.strip() if isinstance(title, str) else ""


def link_title(url):
    """The title of the video or playlist a link opens: YouTube's oEmbed
    answer, else what yt-dlp reads without downloading anything, else ""."""
    quick = oembed_title(url)
    if quick:
        return quick
    try:
        tools = get_tools(lambda msg: None)
    except (magpie_tools.ToolError, OSError) as exc:
        dlog(f"title: tools unavailable: {exc}")
        return ""
    scope = ["--playlist-items", "1"] if is_playlist_link(url) else ["--no-playlist"]
    argv = [*yt_dlp_base(tools, load_config()), "--skip-download", "--dump-single-json", "--flat-playlist",
            *scope, "--", url]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=45, **popen_kwargs())
    except (OSError, subprocess.TimeoutExpired) as exc:
        dlog(f"title: yt-dlp did not answer for {url}: {exc}")
        return ""
    try:
        info = json.loads(proc.stdout) if proc.returncode == 0 else None
    except ValueError:
        info = None
    title = info.get("title") if isinstance(info, dict) else None
    if not isinstance(title, str):
        dlog(f"title: none for {url} (exit {proc.returncode}): {proc.stderr[-300:] if proc.stderr else ''}")
        return ""
    return title.strip()


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def link_details(url):
    """{} when yt-dlp can't read the link."""
    try:
        tools = get_tools(lambda msg: None)
    except (magpie_tools.ToolError, OSError) as exc:
        dlog(f"details: tools unavailable: {exc}")
        return {}
    playlist = is_playlist_link(url)
    scope = ["--flat-playlist"] if playlist else ["--no-playlist"]
    argv = [*yt_dlp_base(tools, load_config()), "--skip-download", "--dump-single-json", *scope, "--", url]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=60, **popen_kwargs())
        info = json.loads(proc.stdout) if proc.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        dlog(f"details: yt-dlp did not answer for {url}: {exc}")
        return {}
    if not isinstance(info, dict):
        dlog(f"details: none for {url} (exit {proc.returncode}): {proc.stderr[-300:] if proc.stderr else ''}")
        return {}
    if playlist:
        entries = []
        for n, entry in enumerate(info.get("entries") or [], start=1):
            if not isinstance(entry, dict):
                continue
            video_url = entry.get("url") or ""
            if urllib.parse.urlsplit(video_url).scheme not in ("http", "https"):
                video_url = "https://www.youtube.com/watch?" + urllib.parse.urlencode({"v": entry.get("id") or video_url})
            entries.append({"url": video_url, "title": _text(entry.get("title")), "track": n})
        return {"playlist": True, "title": _text(info.get("title")), "entries": entries}
    artists = info.get("artists")
    artist = ", ".join(a for a in artists if isinstance(a, str)) if isinstance(artists, list) else _text(info.get("artist"))
    track = info.get("track_number")
    return {"playlist": False,
            "title": _text(info.get("track")) or _text(info.get("title")),
            "artist": artist.strip(),
            "album": _text(info.get("album")),
            "track": track if isinstance(track, int) and not isinstance(track, bool) else 0}


def playlist_entries(tools, config, url):
    """The (video URL, title) of each video in a playlist, in order, and the
    playlist's own title. Raises RuntimeError with yt-dlp's message when the
    playlist cannot be read."""
    argv = [*yt_dlp_base(tools, config), "--flat-playlist", "--dump-json", "--", url]
    dlog(f"extracting playlist: {argv}")
    proc = subprocess.run(argv, capture_output=True, timeout=120, **popen_kwargs())
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-500:] if proc.stderr else f"exit code {proc.returncode}")
    items, playlist_title = [], ""
    for line in proc.stdout.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        video_url = entry.get("webpage_url") or entry.get("url") or ""
        if urllib.parse.urlsplit(video_url).scheme not in ("http", "https"):
            video_url = "https://www.youtube.com/watch?" + urllib.parse.urlencode(
                {"v": entry.get("id") or video_url})
        items.append((video_url, entry.get("title") or ""))
        playlist_title = playlist_title or entry.get("playlist_title") or entry.get("playlist") or ""
    return items, playlist_title


def download_playlist_parallel(plan, is_audio, dest_dir, tools, send_progress, config):
    from concurrent.futures import ThreadPoolExecutor

    items = [(entry["url"], file["name"], file["fields"]) for entry, file in zip(plan["entries"], plan["files"])]
    total = len(items)
    if total == 0:
        send_progress({"type": "done", "ok": False, "action": "none",
                       "error": "This playlist is empty, or it's private."})
        return

    dlog(f"playlist: {total} items, downloading 3 at a time")
    send_progress({"type": "progress", "phase": "playlist_item", "current": 0, "total": total})

    lock = Lock()
    completed = [0]
    failed = [0]
    failed_titles = []
    produced = []
    links = {}

    def dl(item):
        video_url, name, fields = item
        link = magpie_library.youtube_link(video_url)
        if name:
            argv = download_argv(tools, config, video_url, str(dest_dir / f"{name}.%(ext)s"), is_audio)
        else:
            argv = download_argv(tools, config, video_url, str(dest_dir / "%(title)s.%(ext)s"), is_audio,
                                 extra=("--trim-filenames", str(MAX_NAME), "--windows-filenames"))
        try:
            code, files, tail = run_download(argv, lambda msg: None)
            ok = code == 0
            if not ok:
                dlog(f"playlist item failed: {video_url}")
                log_failure(code, tail, argv)
        except OSError as e:
            dlog(f"playlist item error: {video_url}: {e}")
            ok, files = False, []
        for p in files:
            strip_quarantine(p)
            if ok:
                write_record(p, dict(fields, title=fields["title"] or p.stem) if is_audio else {}, tools["ffmpeg"], link)
        with lock:
            produced.extend(files)
            links.update({str(p): link for p in files})
            if ok:
                completed[0] += 1
            else:
                failed[0] += 1
                if fields["title"]:
                    failed_titles.append(fields["title"])
            send_progress({"type": "progress", "phase": "playlist_item",
                           "current": completed[0] + failed[0], "total": total})

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(dl, items))

    dest_label = place_label(dest_dir, config)
    noun = "songs" if is_audio else "videos"
    if completed[0] == 0:
        send_progress({"type": "done", "ok": False, "action": "retry",
                       "error": f"None of the {total} {noun} could be downloaded. "
                                "YouTube may be refusing them; try again in a few minutes."})
        return
    track_ids = {}
    suffix, backup_status, backup_detail = run_backup(
        produced, config["ibroadcast_upload"], is_audio, send_progress, track_ids)
    index_stash(produced, dest_dir, track_ids, backup_status, backup_detail, links)
    saved = f"Saved {total} {noun}" if failed[0] == 0 else f"Saved {completed[0]} of {total} {noun}"
    msg = f"{saved} to {dest_label}{suffix}"
    if failed[0]:
        names = ", ".join(f"“{t}”" for t in failed_titles[:5])
        more = f" and {len(failed_titles) - 5} more" if len(failed_titles) > 5 else ""
        msg += (f". {failed[0]} couldn't be downloaded: {names}{more}" if names
                else f". {failed[0]} couldn't be downloaded")
    done = {"type": "done", "ok": True, "path": str(dest_dir), "message": msg}
    if failed[0]:
        done["partial"] = True
    send_progress(attach_backup_error(done, backup_status, backup_detail))


# ---------------------------------------------------------------------------
# Server startup
# ---------------------------------------------------------------------------

def prepare_tools():
    """Download any missing tool at startup, so the first stash doesn't wait
    for it. A failure here is retried by the stash itself."""
    try:
        with _TOOLS_LOCK:
            if magpie_tools.missing():
                magpie_tools.install(log=dlog)
    except Exception as exc:
        dlog(f"tools: could not prepare at startup: {exc}")


def write_token():
    try:
        TOKEN_PATH.write_text(AUTH_TOKEN, encoding="utf-8")
        if sys.platform != "win32":
            TOKEN_PATH.chmod(0o600)
        dlog(f"token written to {TOKEN_PATH}")
    except OSError as exc:
        dlog(f"failed to write token file: {exc}")
        sys.stderr.write(f"warning: could not write {TOKEN_PATH}: {exc}\n")


def trust_certificates():
    """The server inside Magpie.app has no list of certificate authorities of
    its own, so every HTTPS request from it fails; it uses certifi's, which
    `make app` bundles."""
    if getattr(sys, "frozen", False):
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())


def main():
    trust_certificates()
    DIRS.ensure()
    dlog(f"=== magpie_server.py {VERSION} starting ===")
    dlog(f"PATH={os.environ.get('PATH', '<unset>')}")
    for old, new in magpie_paths.migrate(DIRS, dlog):
        print(f"Moved {old} to {new}", flush=True)

    ensure_config_file()
    config = load_config()
    if not config["ibroadcast_upload"]:
        backup_state = "off (ibroadcast_upload is false)"
    elif magpie_ibroadcast.load_token() is None:
        backup_state = "on, but not connected to iBroadcast yet"
    else:
        backup_state = "on"
    dlog(f"config: {CONFIG_PATH}")
    dlog(f"audio -> {config['audio_dir']}")
    dlog(f"video -> {config['video_dir']}")
    dlog(f"tools: {DIRS.bin} (missing: {magpie_tools.missing() or 'none'})")
    dlog(f"ibroadcast backup: {backup_state}")
    print(f"Config: {CONFIG_PATH}", flush=True)
    print(f"  audio_dir: {config['audio_dir']}", flush=True)
    print(f"  video_dir: {config['video_dir']}", flush=True)
    print(f"  ibroadcast backup: {backup_state}", flush=True)
    print(f"Log: {LOG_PATH}", flush=True)

    write_token()

    # Print token to stdout so whatever started the server can capture it
    print(f"MAGPIE_TOKEN={AUTH_TOKEN}", flush=True)
    dlog(f"auth token: {AUTH_TOKEN}")

    global JOBS, RUNNER, ACTIVITY, ACTIVITY_RUNNER
    JOBS = magpie_jobs.JobStore()
    RUNNER = magpie_jobs.JobRunner(JOBS, run_stash, dlog)
    dlog(f"jobs: {magpie_jobs.DB_PATH}")
    ACTIVITY = magpie_activity.ActivityStore()
    seed_library_folders(JOBS)
    start_library()
    ACTIVITY_RUNNER = magpie_activity.ActivityRunner(ACTIVITY, run_activity, undo_activity, dlog)
    ACTIVITY_RUNNER.resume()
    Thread(target=prepare_tools, name="magpie-tools", daemon=True).start()
    resumed = JOBS.requeue_unfinished()
    for job_id in resumed:
        RUNNER.submit(job_id)
    if resumed:
        dlog(f"resuming {len(resumed)} job(s) left unfinished by the last run: {resumed}")

    server = MagpieHTTPServer((LISTEN_HOST, LISTEN_PORT), MagpieHandler)
    dlog(f"listening on http://{LISTEN_HOST}:{LISTEN_PORT}")
    print(f"Magpie server {VERSION} listening on http://{LISTEN_HOST}:{LISTEN_PORT}", flush=True)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        dlog("shutting down (KeyboardInterrupt)")
        print("\nshutting down", flush=True)
    finally:
        server.server_close()
        dlog("server closed")


if __name__ == "__main__":
    main()
