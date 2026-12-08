#!/usr/bin/env python3
"""iBroadcast backup for Magpie.

Pushes a finished stash into the user's iBroadcast library.

Auth is OAuth 2.0 device code: run `make ibroadcast-login` once, approve in a
browser, and the refresh token keeps the server authorized from then on.

The API shape here follows iBroadcast's official Python uploader:
https://github.com/iBroadcastMediaServices/ibroadcast-uploaders

Standard library only.
"""

import base64
import hashlib
import json
import mimetypes
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import magpie_paths

OAUTH_DEVICE_URL = "https://oauth.ibroadcast.com/device/code"
OAUTH_TOKEN_URL = "https://oauth.ibroadcast.com/token"
UPLOAD_URL = "https://upload.ibroadcast.com"
LIBRARY_URL = "https://library.ibroadcast.com"
API_URL = "https://api.ibroadcast.com/"

# The client id published in iBroadcast's own uploader script. There is no
# developer registration step; every community uploader uses this value.
CLIENT_ID = "de4ce836a9fb11f0bc7fb49691aa2236"
# Upload for backups; read and write the library so the app can rename and
# delete tracks in place.
SCOPES = "user.account:read user.upload user.library:read user.library:write"

USER_AGENT = "Magpie stash uploader"
UPLOAD_METHOD = "magpie"

TOKEN_PATH = magpie_paths.DIRS.ibroadcast_token

# Checksums this machine has uploaded. Needed because iBroadcast's own index
# lags behind processing — see load_sent().
SENT_PATH = magpie_paths.DIRS.ibroadcast_sent

NAMES_PATH = magpie_paths.DIRS.ibroadcast_names

# iBroadcast is a music service; video stashes are never sent.
AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma", ".aiff"}

# Refresh a little early so a long upload cannot start on a token that expires
# mid-flight.
EXPIRY_SKEW_SECONDS = 120

NETWORK_TIMEOUT = 60
UPLOAD_TIMEOUT = 600

# After an upload, how long to wait for the track to appear in the library
# before reporting it missing, and how often to look. iBroadcast accepts a
# file before processing it, and sometimes never lists it at all; a new upload
# can take a minute or more to appear.
CONFIRM_TIMEOUT = 15 * 60
CONFIRM_INTERVAL = 2


class IBroadcastError(Exception):
    """Any failure talking to iBroadcast. Never fatal to a stash.

    The message is written for the person using Magpie; action says which
    button fixes it. Technical detail goes to the log, never into the message."""

    def __init__(self, message, action="retry", detail=""):
        super().__init__(message)
        self.action = action
        self.detail = detail


# What a person sees for each kind of failure.
NOT_CONNECTED = "Magpie isn't connected to iBroadcast."
EXPIRED = "Magpie's connection to iBroadcast has expired."
OFFLINE = "Magpie can't reach iBroadcast. Check your internet connection."
BUSY = "iBroadcast is busy right now. Try again in a minute."
TOO_LARGE = "iBroadcast won't take a file this large."
REFUSED = "iBroadcast refused that change. Try again in a minute."
NO_PERMISSION = "Magpie needs your permission to change songs in iBroadcast."


def not_connected():
    return IBroadcastError(NOT_CONNECTED, "connect_ibroadcast")


# ---------------------------------------------------------------------------
# Low-level HTTP (stdlib only)
# ---------------------------------------------------------------------------

def _request(url, data=None, headers=None, method=None, timeout=NETWORK_TIMEOUT):
    """Returns (status_code, body_bytes).

    An HTTP error status is returned rather than raised, because iBroadcast
    puts the useful error text in the body of a 4xx. No connection at all
    raises IBroadcastError(OFFLINE)."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise IBroadcastError(OFFLINE, "retry", f"{url}: {exc}") from None


def _plain_text(detail, limit=200):
    """Auth failures come back as a full HTML error page; the markup is noise in a
    tooltip, so tags are dropped and whitespace collapsed."""
    if detail is None:
        return ""
    if isinstance(detail, (dict, list)):
        detail = json.dumps(detail)
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", "replace")
    text = str(detail)
    if "<" in text and ">" in text:
        kept, depth = [], 0
        for char in text:
            if char == "<":
                depth += 1
            elif char == ">":
                depth = max(depth - 1, 0)
            elif depth == 0:
                kept.append(char)
        text = "".join(kept)
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _describe_failure(url, status, detail=None):
    logged = f"HTTP {status} from {url}: {_plain_text(detail)}"
    if status == 401:
        return IBroadcastError(EXPIRED, "connect_ibroadcast", logged)
    if status == 403:
        return IBroadcastError(NO_PERMISSION, "connect_ibroadcast", logged)
    if status == 413:
        return IBroadcastError(TOO_LARGE, "none", logged)
    if status == 429 or 500 <= status < 600:
        return IBroadcastError(BUSY, "retry", logged)
    return IBroadcastError(REFUSED, "retry", logged)


def _json_request(url, data=None, headers=None, method=None, timeout=NETWORK_TIMEOUT):
    status, body = _request(url, data=data, headers=headers, method=method, timeout=timeout)
    try:
        return status, json.loads(body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise _describe_failure(url, status, body)


def _form(fields):
    return urllib.parse.urlencode(fields).encode("utf-8")


def _escape_quotes(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _multipart(fields, file_field, filename, payload):
    boundary = "----magpie" + secrets.token_hex(16)
    chunks = []
    for key, value in fields.items():
        chunks.append(
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="{_escape_quotes(key)}"\r\n\r\n'
            f'{value}\r\n'.encode("utf-8")
        )
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    chunks.append(
        f'--{boundary}\r\n'
        f'Content-Disposition: form-data; name="{_escape_quotes(file_field)}"; '
        f'filename="{_escape_quotes(filename)}"\r\n'
        f'Content-Type: {content_type}\r\n\r\n'.encode("utf-8")
    )
    chunks.append(payload)
    chunks.append(f'\r\n--{boundary}--\r\n'.encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------------------
# Token storage
# ---------------------------------------------------------------------------

def _dpapi(data, protect):
    """Encrypt (protect=True) or decrypt bytes with Windows DPAPI, which ties
    them to this Windows user account. File permission bits do not protect a
    file on Windows, so the token is stored encrypted instead."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    crypt32 = ctypes.windll.crypt32
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(blob_in), ctypes.c_wchar_p("Magpie iBroadcast token"),
                                      None, None, None, 0, ctypes.byref(blob_out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0,
                                        ctypes.byref(blob_out))
    if not ok:
        raise OSError(ctypes.GetLastError(), "DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def load_token():
    """Return the stored token dict, or None if absent or unreadable."""
    try:
        with open(TOKEN_PATH, encoding="utf-8") as f:
            token = json.load(f)
        if sys.platform == "win32" and isinstance(token, dict) and "dpapi" in token:
            token = json.loads(_dpapi(base64.b64decode(token["dpapi"]), protect=False))
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
        return None
    if not isinstance(token, dict) or "access_token" not in token:
        return None
    return token


def save_token(token):
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(token, indent=2)
    if sys.platform == "win32":
        text = json.dumps({"dpapi": base64.b64encode(_dpapi(text.encode("utf-8"), protect=True)).decode("ascii")})
    # Create with 0600 from the start rather than chmod-ing after writing, so
    # the secret is never briefly world-readable.
    fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.write("\n")


def forget_token():
    try:
        TOKEN_PATH.unlink()
    except FileNotFoundError:
        pass


def _stamp_expiry(token):
    token["expires_at"] = time.time() + float(token.get("expires_in", 0))
    return token


def _auth_header(token):
    return f"{token.get('token_type', 'Bearer')} {token['access_token']}"


# ---------------------------------------------------------------------------
# OAuth device-code flow
# ---------------------------------------------------------------------------

def request_device_code():
    url = OAUTH_DEVICE_URL + "?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "scope": SCOPES,
    })
    status, obj = _json_request(url, headers={"User-Agent": USER_AGENT})
    if status >= 400:
        raise IBroadcastError("iBroadcast didn't open its approval page. Try again in a minute.", "retry",
                              f"device code: {obj.get('error_description') or obj}")
    return obj


def exchange_device_code(device_code):
    """Returns the token dict, the string 'pending' while the user has not yet
    approved in their browser, or 'expired' once the code can no longer be
    used and a fresh one is needed."""
    body = _form({
        "client_id": CLIENT_ID,
        "grant_type": "device_code",
        "device_code": device_code,
    })
    status, obj = _json_request(
        OAUTH_TOKEN_URL, data=body,
        headers={"User-Agent": USER_AGENT,
                 "Content-Type": "application/x-www-form-urlencoded"})
    if status >= 400:
        if obj.get("error") == "authorization_pending":
            return "pending"
        # iBroadcast answers an expired code with invalid_grant ("device code
        # has expired"); expired_token is the standard device-flow name.
        if obj.get("error") in ("expired_token", "invalid_grant"):
            return "expired"
        raise IBroadcastError("iBroadcast didn't approve Magpie.",
                              "connect_ibroadcast", f"authorization: {obj.get('error_description') or obj}")
    return _stamp_expiry(obj)


def refresh_token(token):
    if not token.get("refresh_token"):
        raise IBroadcastError(EXPIRED, "connect_ibroadcast", "stored token has no refresh_token")
    body = _form({
        "client_id": CLIENT_ID,
        "grant_type": "refresh_token",
        "refresh_token": token["refresh_token"],
    })
    status, obj = _json_request(
        OAUTH_TOKEN_URL, data=body,
        headers={"User-Agent": USER_AGENT,
                 "Content-Type": "application/x-www-form-urlencoded"})
    if status >= 400:
        raise IBroadcastError(EXPIRED, "connect_ibroadcast",
                              f"token refresh: {obj.get('error_description') or obj}")
    # Some providers omit refresh_token on refresh; keep the one we have.
    obj.setdefault("refresh_token", token["refresh_token"])
    return _stamp_expiry(obj)


def usable_token(log=lambda m: None):
    """Return a non-expired token dict, refreshing if needed, or None.

    None means 'not set up' — the caller should skip the upload, not fail."""
    token = load_token()
    if token is None:
        return None
    if token.get("expires_at", 0) - EXPIRY_SKEW_SECONDS > time.time():
        return token
    log("ibroadcast: access token expired, refreshing")
    token = refresh_token(token)
    save_token(token)
    return token


# ---------------------------------------------------------------------------
# Library + upload
# ---------------------------------------------------------------------------

def library_md5s(token):
    status, obj = _json_request(
        UPLOAD_URL, data=b"", headers={"Authorization": _auth_header(token),
                                       "User-Agent": USER_AGENT})
    if status >= 400:
        raise _describe_failure(UPLOAD_URL, status, obj)
    return set(obj.get("md5") or [])


def fetch_library(token):
    """Return the whole library: tracks, albums, artists, playlists, tags, trash.

    Each section except tags is {id: [values...], "map": {field: index}} —
    see https://help.ibroadcast.com/developer/components/library"""
    body = json.dumps({
        "client": UPLOAD_METHOD,
        "version": "1",
        "device_name": USER_AGENT,
        "user_agent": USER_AGENT,
        "mode": "library",
    }).encode("utf-8")
    status, obj = _json_request(
        LIBRARY_URL, data=body,
        headers={"Authorization": _auth_header(token),
                 "User-Agent": USER_AGENT,
                 "Content-Type": "application/json"})
    if status >= 400:
        raise _describe_failure(LIBRARY_URL, status, obj)
    if obj.get("authenticated") is False:
        raise _describe_failure(LIBRARY_URL, 401)
    if not obj.get("result") or "library" not in obj:
        raise IBroadcastError("Magpie couldn't read your iBroadcast library. Try again in a minute.", "retry",
                              f"library: {_plain_text(obj.get('message') or obj)}")
    return obj["library"]


# ---------------------------------------------------------------------------
# Editing the library: rename, move between albums, delete
# ---------------------------------------------------------------------------
#
# update_track, trash, restore and empty_trash are the requests iBroadcast's
# own web editor sends (iBroadcastLibraryEditor.js and iBroadcastUI.js). They
# are not in the public API reference, so every edit is confirmed afterwards
# from a fresh library download rather than from the reply alone.

def api(mode, token, **fields):
    """Raises IBroadcastError when the request fails, the
    session is refused, or iBroadcast answers result: false."""
    body = json.dumps({
        "client": UPLOAD_METHOD,
        "version": "1",
        "device_name": USER_AGENT,
        "user_agent": USER_AGENT,
        "mode": mode,
        **fields,
    }).encode("utf-8")
    status, obj = _json_request(
        API_URL + mode, data=body,
        headers={"Authorization": _auth_header(token),
                 "User-Agent": USER_AGENT,
                 "Content-Type": "application/json"})
    if status >= 400:
        raise _describe_failure(API_URL + mode, status, obj)
    if obj.get("authenticated") is False:
        raise _describe_failure(API_URL + mode, 401)
    if obj.get("result") is False:
        raise IBroadcastError(REFUSED, "retry", f"{mode}: {_plain_text(obj.get('message') or obj)}")
    return obj


def update_tracks(rows, token):
    """Change tracks in place. Each row is {"file_id": track id, ...fields}:
    title, track_no, year (a string), genre, album_id with album, and
    artist_id with artist. A track only moves to an album or artist that
    exists, so create_album and create_artist come first for a new one.
    Plays, ratings and playlists stay."""
    for start in range(0, len(rows), 500):   # the web editor's batch size
        api("update_track", token, tracks=rows[start:start + 500])


def create_artist(name, token):
    reply = api("create_artist", token, name=name)
    if not reply.get("artist_id"):
        raise IBroadcastError(REFUSED, "retry", f"create_artist: {_plain_text(reply)}")
    return int(reply["artist_id"])


def create_album(name, artist_id, token):
    """An album left with no tracks disappears on its own."""
    reply = api("create_album", token, name=name, artist_id=int(artist_id or 0))
    if not reply.get("album_id"):
        raise IBroadcastError(REFUSED, "retry", f"create_album: {_plain_text(reply)}")
    return int(reply["album_id"])


def trash_tracks(track_ids, token):
    """Move tracks to iBroadcast's trash, where restore_tracks can bring them
    back with their plays and playlists."""
    ids = [int(t) for t in track_ids]
    if ids:
        api("trash", token, tracks=ids)


def restore_tracks(track_ids, token):
    ids = [int(t) for t in track_ids]
    if ids:
        api("restore", token, tracks=ids)


def empty_trash(track_ids, token):
    """Empties iBroadcast's whole trash, whatever ids it is given: its web
    app sends this only from its Empty Trash button. Without ids it removes
    nothing."""
    ids = [int(t) for t in track_ids]
    if ids:
        api("empty_trash", token, tracks=ids)


def delete_tracks(track_ids, token):
    """Delete tracks for good. iBroadcast has no request that deletes one
    track for good, so this empties the whole trash, taking everything else
    in it too."""
    trash_tracks(track_ids, token)
    empty_trash(track_ids, token)


def library_lastmodified(token):
    """iBroadcast's timestamp of the latest library change, from a status
    request. It changes with every edit, so an unchanged value means the
    library has not changed since it was last downloaded."""
    obj = api("status", token)
    status = obj.get("status") if isinstance(obj.get("status"), dict) else {}
    return str(status.get("lastmodified") or "")


STREAMING_URL = "https://streaming.ibroadcast.com"


def download_track(track_id, file_path, dest, token):
    """Save one track to dest through iBroadcast's streaming server, which
    signs a request with the access token and the account's user id. The
    stream is at the account's bitrate (128 kbps without Premium), not the
    file as uploaded. Written beside dest first, so dest is never partial."""
    if not file_path:
        raise IBroadcastError("iBroadcast has no file for this song.", "none", f"track {track_id}: empty file field")
    user = api("status", token).get("user") or {}
    query = urllib.parse.urlencode({
        "Expires": int(time.time()), "Signature": token["access_token"], "file_id": int(track_id),
        "user_id": user.get("id") or "", "platform": UPLOAD_METHOD, "version": "1"})
    url = f"{STREAMING_URL}{file_path}?{query}"
    try:
        status, body = _request(url, headers={"User-Agent": USER_AGENT}, timeout=UPLOAD_TIMEOUT)
    except IBroadcastError as exc:   # its detail holds the signed URL; keep the token out of the log
        raise IBroadcastError(str(exc), exc.action, f"{STREAMING_URL} track {track_id}: no connection") from None
    if status >= 400:
        raise _describe_failure(STREAMING_URL, status, body)
    if not body:
        raise IBroadcastError("iBroadcast sent an empty file. Try again in a minute.", "retry", f"track {track_id}: 0 bytes")
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".downloading")
    tmp.write_bytes(body)
    os.replace(tmp, dest)
    return dest


def decode_table(table):
    """{id: {field: value}} for one library table ({"map": {...}, id: [...]})."""
    table = table if isinstance(table, dict) else {}
    fields = {name: index for name, index in table.get("map", {}).items() if isinstance(index, int)}
    out = {}
    for key, values in table.items():
        if key == "map" or not str(key).isdigit() or not isinstance(values, list):
            continue
        out[int(key)] = {name: (values[index] if index < len(values) else None)
                         for name, index in fields.items()}
    return out


def load_sent():
    """MD5 -> when this machine uploaded it (Unix time).

    iBroadcast accepts an upload before it finishes processing it, so a file
    sent a minute ago can still be absent from the library. Such a file must
    be waited for, not sent again; the time says whether it is that recent."""
    try:
        with open(SENT_PATH) as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if isinstance(data, dict):
        return {k: float(v) for k, v in data.items() if isinstance(v, (int, float))}
    if isinstance(data, list):
        return {k: 0.0 for k in data if isinstance(k, str)}
    return {}


def record_sent(digests):
    if not digests:
        return
    merged = load_sent()
    now = time.time()
    merged.update({d: now for d in digests})
    _write_sent(merged)


def forget_sent(digests):
    """A file whose track was deleted is no longer on its way to iBroadcast,
    so sending it again must not wait for the deleted copy."""
    sent = load_sent()
    kept = {d: when for d, when in sent.items() if d not in set(digests)}
    if len(kept) != len(sent):
        _write_sent(kept)


def _write_sent(sent):
    try:
        SENT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(SENT_PATH, "w") as f:
            json.dump(sent, f, sort_keys=True)
    except OSError:
        pass


def load_uploaded_names():
    """Return the set of basenames (without extension) uploaded to iBroadcast."""
    try:
        with open(NAMES_PATH) as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return set()
    return set(data) if isinstance(data, list) else set()


def record_uploaded_names(names):
    if not names:
        return
    merged = load_uploaded_names() | set(names)
    try:
        NAMES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(NAMES_PATH, "w") as f:
            json.dump(sorted(merged), f)
    except OSError:
        pass


def _listed(token):
    """(track id, title, size) of every library track not in the trash."""
    tracks = fetch_library(token).get("tracks", {})
    # The tracks map also holds nested sub-maps; only integer indexes are
    # fields of the row itself.
    fields = {name: index for name, index in tracks.get("map", {}).items()
              if isinstance(index, int)}
    rows = []
    for key, values in sorted(tracks.items(), key=lambda kv: str(kv[0])):
        if key == "map" or not str(key).isdigit():
            continue
        row = {name: values[index] for name, index in fields.items() if index < len(values)}
        if not row.get("trashed"):
            rows.append((int(key), (row.get("title") or "").strip(), row.get("size")))
    return rows


def _track_for(path, digest, rows, md5s):
    """The library track that is this file: the one with its title and exact
    byte size (iBroadcast's size is the uploaded byte count), or, when the
    checksum list has the file, the only track of its exact size. The checksum
    list alone never counts: it still holds files whose tracks were deleted."""
    path = Path(path)
    size = path.stat().st_size
    for tid, title, listed_size in rows:
        if title == path.stem and listed_size == size:
            return tid
    if md5s is not None and digest in md5s:
        same_size = [tid for tid, _, listed_size in rows if listed_size == size]
        if len(same_size) == 1:
            return same_size[0]
    return None


def in_library(files, token):
    """The paths in files ({path: md5}) that iBroadcast's library lists."""
    rows = _listed(token)
    found = {p for p, digest in files.items() if _track_for(p, digest, rows, None)}
    rest = {p: digest for p, digest in files.items() if p not in found}
    if rest:
        md5s = library_md5s(token)
        found |= {p for p, digest in rest.items() if _track_for(p, digest, rows, md5s)}
    return found


def listed_track_ids(paths, token, digests=None):
    """{path: track id} for the paths the library lists, found as in_library
    finds them. digests ({path: md5}) lets a file whose title tag differs from
    its name be found by its checksum and size."""
    rows = _listed(token)
    digests = digests or {}
    md5s = library_md5s(token) if digests else None
    out = {}
    for p in paths:
        tid = _track_for(p, digests.get(p), rows, md5s)
        if tid:
            out[str(p)] = tid
    return out


def _fill_track_ids(paths, token, track_ids, log, digests=None):
    """A failure here only costs the pairing, never the backup's result."""
    if track_ids is None or not paths:
        return
    try:
        track_ids.update(listed_track_ids(paths, token, digests))
    except (IBroadcastError, OSError) as exc:
        log(f"ibroadcast: could not look up track ids: {exc}")


def file_md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def upload_file(path, token):
    path = Path(path)
    payload = path.read_bytes()
    body, content_type = _multipart(
        {"file_path": path.name, "method": UPLOAD_METHOD},
        "file", path.name, payload)
    headers = {
        "Authorization": _auth_header(token),
        "User-Agent": USER_AGENT,
        "Content-Type": content_type,
    }
    status, obj = _json_request(UPLOAD_URL, data=body, headers=headers,
                                timeout=UPLOAD_TIMEOUT)
    if status >= 400:
        raise _describe_failure(UPLOAD_URL, status, obj)
    if obj.get("result") is False:
        raise IBroadcastError(f"iBroadcast didn't accept “{path.stem}”.", "retry",
                              f"upload {path.name}: {_plain_text(obj.get('message') or obj)}")
    return obj


def wait_until_listed(files, token, log=lambda m: None,
                      progress=lambda phase, done, total: None):
    """Poll until every file in files ({path: md5}) is listed in the library.

    Returns the paths still missing when CONFIRM_TIMEOUT runs out. A failed
    poll is logged and retried rather than fatal: a network blip during the
    wait says nothing about whether the upload landed."""
    waiting = dict(files)
    total = len(files)
    deadline = time.time() + CONFIRM_TIMEOUT
    while True:
        try:
            token = usable_token(log) or token   # a long wait can outlive the token
            for path in in_library(waiting, token):
                del waiting[path]
        except IBroadcastError as exc:
            log(f"ibroadcast: could not check the library, will retry: {exc}")
        progress("confirming", total - len(waiting), total)
        if not waiting or time.time() >= deadline:
            return list(waiting)
        time.sleep(CONFIRM_INTERVAL)


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------

def backup(paths, log=lambda m: None, progress=lambda phase, done, total: None, track_ids=None):
    """progress(phase, done, total) reports "backing_up" before each upload and
    "confirming" while waiting for the library to list them. When track_ids
    is a dict, it receives {path: track id} for every file the library lists
    by title and size.

    Returns (status, detail, action). detail is written for the person
    using Magpie; action names the button that helps ("connect_ibroadcast",
    "retry", or "" for none). status is one of:
      'confirmed'    — uploaded, and iBroadcast now lists every file
      'skipped'      — iBroadcast already lists every file, or none was audio
      'unconfirmed'  — accepted, but not listed after CONFIRM_TIMEOUT
      'no_login'     — no token stored; nothing was attempted
      'failed'       — something went wrong; the local files are untouched

    A file counts as already there only if iBroadcast's library lists it.
    Magpie's own record of what it sent decides just one thing: whether a
    file not listed yet was sent so recently that it is still processing, in
    which case it is waited for instead of sent twice.

    Never raises: a backup problem must not turn a successful stash into a
    failed one."""
    audio = [Path(p) for p in paths
             if Path(p).suffix.lower() in AUDIO_SUFFIXES and Path(p).is_file()]
    if not audio:
        return "skipped", "", ""

    try:
        token = usable_token(log)
        if token is None:
            return "no_login", "Not backed up: Magpie isn't connected to iBroadcast.", "connect_ibroadcast"

        digests = {p: file_md5(p) for p in audio}
        listed = in_library(digests, token)
        pending = [p for p in audio if p not in listed]
        if not pending:
            log(f"ibroadcast: already in library: {', '.join(p.name for p in audio)}")
            _fill_track_ids(audio, token, track_ids, log, digests)
            return "skipped", "", ""

        sent = load_sent()
        for index, path in enumerate(pending, 1):
            progress("backing_up", index, len(pending))
            if time.time() - sent.get(digests[path], 0) < CONFIRM_TIMEOUT:
                log(f"ibroadcast: {path.name} was sent minutes ago and is "
                    "still processing; waiting for it instead of sending it twice")
                continue
            log(f"ibroadcast: uploading {path.name}")
            upload_file(path, token)
            # Record before the library lists it, so a repeat run in the next
            # few minutes waits for this copy instead of sending another.
            record_sent([digests[path]])
        record_uploaded_names([p.stem for p in pending])

        missing = wait_until_listed({p: digests[p] for p in pending}, token, log, progress)
        _fill_track_ids([p for p in audio if p not in missing], usable_token(log) or token, track_ids, log, digests)
        if missing:
            names = ", ".join(p.name for p in missing)
            log(f"ibroadcast: accepted but not listed after {CONFIRM_TIMEOUT // 60} minutes: {names}")
            return "unconfirmed", ("iBroadcast hasn't shown this song yet. It can take a while; "
                                   "Magpie keeps checking and shows it in iBroadcast when it appears."), ""
        return "confirmed", "", ""
    except IBroadcastError as exc:
        log(f"ibroadcast: {exc} ({exc.detail})")
        return "failed", f"Not backed up: {exc}", exc.action
    except Exception as exc:
        log(f"ibroadcast: unexpected failure: {exc}")
        return "failed", "Not backed up: something went wrong while uploading to iBroadcast.", "retry"


# ---------------------------------------------------------------------------
# CLI — `make ibroadcast-login` / `make ibroadcast-status`
# ---------------------------------------------------------------------------

def _with_scheme(url):
    """iBroadcast returns verification_uri without a scheme, which most
    terminals will not turn into a clickable link."""
    if not url:
        return url
    return url if "://" in url else "https://" + url


class Connection:
    """start() opens iBroadcast's approval page flow in the background: it gets a
    code, waits for the user to approve it in the browser, and gets a fresh
    code whenever one expires, for up to total_seconds. view() says where it
    stands, in words a person can act on."""

    NEEDED = set(SCOPES.split())

    def __init__(self, log=lambda m: None, total_seconds=900):
        import threading
        self.log, self.total_seconds = log, total_seconds
        self.lock = threading.Lock()
        self.state, self.url, self.code, self.message = "idle", "", "", ""
        self.thread = None
        # Called once a connection succeeds, so work that was waiting for it
        # (backups, renames, deletes) goes ahead without the person asking.
        self.on_connected = lambda: None

    def reset(self):
        with self.lock:
            if self.state != "waiting":
                self.state, self.message, self.url, self.code = "idle", "", "", ""

    def _token_state(self):
        token = load_token()
        if token is None:
            return "not_connected"
        granted = token.get("scope") or ""
        granted = set(granted.split() if isinstance(granted, str) else granted)
        return "connected" if self.NEEDED <= granted else "needs_permission"

    def view(self):
        with self.lock:
            account = self._token_state()
            busy = self.state == "waiting"
            return {
                "account": account,               # connected / needs_permission / not_connected
                "connecting": busy,
                "url": self.url if busy else "",
                "code": self.code if busy else "",
                "message": self.message,
            }

    def start(self):
        import threading
        with self.lock:
            if self.state == "waiting" and self.thread and self.thread.is_alive():
                return self.view_unlocked()
            self.state, self.message = "waiting", ""
            self.url = self.code = ""
            self.thread = threading.Thread(target=self._run, name="magpie-ibroadcast-connect", daemon=True)
            self.thread.start()
        # Give the first code a moment to arrive, so the caller can open it.
        for _ in range(50):
            with self.lock:
                if self.url or self.state != "waiting":
                    break
            time.sleep(0.1)
        return self.view()

    def view_unlocked(self):
        return {"account": self._token_state(), "connecting": True, "url": self.url,
                "code": self.code, "message": self.message}

    def _run(self):
        give_up_at = time.time() + self.total_seconds
        try:
            while time.time() < give_up_at:
                device = request_device_code()
                with self.lock:
                    self.url = _with_scheme(device.get("verification_uri_complete")) or \
                        _with_scheme(device.get("verification_uri"))
                    self.code = device.get("user_code", "")
                interval = max(int(device.get("interval", 5)), 1)
                code_dies_at = time.time() + int(device.get("expires_in", 180))
                while time.time() < code_dies_at and time.time() < give_up_at:
                    result = exchange_device_code(device["device_code"])
                    if result == "expired":
                        break
                    if result != "pending":
                        save_token(result)
                        self.log("ibroadcast: connected from the app")
                        with self.lock:
                            self.state, self.message = "connected", ""
                        try:
                            self.on_connected()
                        except Exception as exc:
                            self.log(f"ibroadcast: after connecting: {exc}")
                        return
                    time.sleep(interval)
            with self.lock:
                self.state = "expired"
                self.message = "The approval page wasn't approved in time."
        except IBroadcastError as exc:
            self.log(f"ibroadcast: connecting failed: {exc} ({exc.detail})")
            with self.lock:
                self.state, self.message = "failed", str(exc)
        except OSError as exc:
            self.log(f"ibroadcast: connecting failed: {exc}")
            with self.lock:
                self.state, self.message = "failed", OFFLINE


def login_cli(total_seconds=900):
    """iBroadcast device codes expire in about three minutes, which is not long
    enough to find the page and sign in. Rather than failing, this requests a
    fresh code and reprints it, so the window that matters is total_seconds."""
    if load_token():
        print(f"A token already exists at {TOKEN_PATH}. Continuing replaces it.\n")

    give_up_at = time.time() + total_seconds
    attempt = 0

    while time.time() < give_up_at:
        attempt += 1
        device = request_device_code()
        interval = max(int(device.get("interval", 5)), 1)
        code_dies_at = time.time() + int(device.get("expires_in", 180))
        complete = _with_scheme(device.get("verification_uri_complete"))

        if attempt == 1:
            print("To authorize Magpie with iBroadcast:\n")
        else:
            print("\nThat code expired. Here is a fresh one:\n")
        if complete:
            print(f"  Open this (code already filled in):\n    {complete}\n")
        print(f"  Or go to {_with_scheme(device.get('verification_uri'))} "
              f"and enter:  {device.get('user_code')}")
        print(f"\n  Valid for {int(code_dies_at - time.time())}s. "
              f"Waiting for approval (Ctrl-C to cancel)...")

        while time.time() < code_dies_at and time.time() < give_up_at:
            result = exchange_device_code(device["device_code"])
            if result == "expired":
                break
            if result != "pending":
                save_token(result)
                print(f"\nAuthorized. Token saved to {TOKEN_PATH} (permissions 600).")
                print("Stashed audio will now be backed up to iBroadcast.")
                return 0
            time.sleep(interval)

    print(f"\nGave up after {total_seconds}s without an approval. Run this again.")
    return 1


def status_cli():
    token = load_token()
    if token is None:
        print(f"Not set up. No token at {TOKEN_PATH}.")
        print("Run: make ibroadcast-login")
        return 1
    print(f"Token file: {TOKEN_PATH}")
    expires_at = token.get("expires_at", 0)
    remaining = int(expires_at - time.time())
    print(f"Access token expires in: {remaining}s"
          f"{' (expired, will refresh)' if remaining <= 0 else ''}")
    try:
        live = usable_token(lambda m: print(f"  {m}"))
        count = len(library_md5s(live))
        print(f"Connected. Library currently holds {count} tracks.")
        return 0
    except IBroadcastError as exc:
        print(f"Token present but not working: {exc}")
        print("Run: make ibroadcast-login")
        return 1


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "login"
    if command == "login":
        sys.exit(login_cli())
    if command == "status":
        sys.exit(status_cli())
    print(f"usage: {sys.argv[0]} [login|status]")
    sys.exit(2)
