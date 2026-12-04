#!/usr/bin/env python3
"""The activity list: every edit, move, delete and sync action asked of the
library, saved to SQLite before it runs.

Entries run one at a time, in the order they were asked for, so a bulk move
and an edit made meanwhile never interleave. Backups, which can wait minutes
for iBroadcast, have a line of their own. An entry unfinished when the server
stops runs again on the next start, and so does an unfinished Undo.

The work is not in this module. The server hands ActivityRunner
run(entry, report), which returns {"results", "undo", "error", "action"},
and undo(entry), which returns {"error", "action"}.
"""

import json
import queue
import secrets
import sqlite3
import time
import traceback
from pathlib import Path
from threading import Condition, RLock, Thread

import magpie_paths

DB_PATH = magpie_paths.DIRS.activity_db

KEEP_SECONDS = 30 * 24 * 60 * 60

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
FINISHED = (DONE, FAILED)

UNDOABLE = ("edit", "move", "delete")

JSON_FIELDS = ("request", "names", "keys", "results", "undo")


class ActivityStore:
    """One lock guards the SQLite connection, and its condition wakes anyone
    waiting for an entry to finish."""

    def __init__(self, path=DB_PATH):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS activity (
                id         TEXT PRIMARY KEY,
                kind       TEXT NOT NULL,
                lane       TEXT NOT NULL,
                request    TEXT NOT NULL,
                names      TEXT NOT NULL,
                keys       TEXT NOT NULL,
                total      INTEGER NOT NULL,
                done       INTEGER NOT NULL,
                state      TEXT NOT NULL,
                results    TEXT NOT NULL,
                undo       TEXT NOT NULL,
                undo_state TEXT NOT NULL,
                error      TEXT NOT NULL,
                action     TEXT NOT NULL,
                purged     INTEGER NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )""")
        self._db.execute("CREATE INDEX IF NOT EXISTS activity_created ON activity (created_at)")
        self._db.commit()
        self._cond = Condition(RLock())

    @staticmethod
    def _full(row):
        if row is None:
            return None
        entry = dict(row)
        for field in JSON_FIELDS:
            entry[field] = json.loads(entry[field])
        return entry

    @staticmethod
    def public(entry):
        """What the app sees: no paths or Undo records."""
        if entry is None:
            return None
        return {key: entry[key] for key in ("id", "kind", "names", "keys", "total", "done", "state", "error",
                                            "action", "results", "created_at", "updated_at")} | {
            "sync_action": entry["request"].get("action", "") if entry["kind"] == "sync" else "",
            "undo": entry["undo_state"],
        }

    def create(self, kind, request, names, keys, total, lane="library"):
        entry_id = secrets.token_hex(8)
        now = time.time()
        with self._cond:
            self._db.execute(
                "INSERT INTO activity VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, '{}', 'null', '', '', '', 0, ?, ?)",
                (entry_id, kind, lane, json.dumps(request), json.dumps(names), json.dumps(keys), total,
                 QUEUED, now, now))
            self._db.commit()
        return entry_id

    def get(self, entry_id):
        with self._cond:
            return self._full(self._db.execute("SELECT * FROM activity WHERE id = ?", (entry_id,)).fetchone())

    def update(self, entry_id, **fields):
        if not fields:
            return
        values = [json.dumps(v) if k in JSON_FIELDS else v for k, v in fields.items()]
        columns = ", ".join(f"{k} = ?" for k in fields)
        with self._cond:
            self._db.execute(f"UPDATE activity SET {columns}, updated_at = ? WHERE id = ?",
                             (*values, time.time(), entry_id))
            self._db.commit()
            self._cond.notify_all()

    def wait(self, entry_id, seconds, field="state"):
        """The entry once its state (or undo_state) has finished, or as it
        stands after seconds."""
        deadline = time.time() + seconds
        with self._cond:
            while True:
                entry = self.get(entry_id)
                left = deadline - time.time()
                if entry is None or entry[field] in FINISHED or left <= 0:
                    return entry
                self._cond.wait(left)

    def recent(self):
        cutoff = time.time() - KEEP_SECONDS
        with self._cond:
            rows = self._db.execute("SELECT * FROM activity WHERE created_at >= ? ORDER BY created_at DESC",
                                    (cutoff,)).fetchall()
        return [self._full(row) for row in rows]

    def newest_undoable(self):
        with self._cond:
            row = self._db.execute(
                "SELECT * FROM activity WHERE undo_state IN ('ready', 'failed') ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        return self._full(row)

    def unfinished(self):
        """(entry, undo?) of everything to run again after a restart, oldest first."""
        with self._cond:
            rows = self._db.execute(
                "SELECT * FROM activity WHERE state IN (?, ?) OR undo_state IN (?, ?) ORDER BY created_at",
                (QUEUED, RUNNING, QUEUED, RUNNING)).fetchall()
        return [(self._full(row), row["undo_state"] in (QUEUED, RUNNING)) for row in rows]

    def deletes(self):
        """Every delete whose files and tracks still wait for Undo or the end."""
        with self._cond:
            rows = self._db.execute(
                "SELECT * FROM activity WHERE kind = 'delete' AND purged = 0 AND undo_state != ?",
                (DONE,)).fetchall()
        return [self._full(row) for row in rows]

    def held_tracks(self):
        """The iBroadcast tracks deletes left in place until Undo or the end."""
        return {record["ib_track_id"] for entry in self.deletes() for record in entry["undo"] or []
                if record.get("ib") == "later" and record.get("ib_track_id") and not record.get("restored")}


class ActivityRunner:
    def __init__(self, store, run, undo, log=lambda m: None):
        self._store, self._run, self._undo, self._log = store, run, undo, log
        self._lanes = {"library": queue.Queue(), "upload": queue.Queue()}
        for lane, line in self._lanes.items():
            Thread(target=self._work, args=(line,), name=f"magpie-activity-{lane}", daemon=True).start()

    def submit(self, entry_id, undo=False):
        entry = self._store.get(entry_id)
        if entry is None:
            return
        if undo:
            self._store.update(entry_id, undo_state=QUEUED)
        else:
            self._store.update(entry_id, state=QUEUED)
        self._lanes["library" if undo else entry["lane"]].put((entry_id, undo))

    def resume(self):
        for entry, undo in self._store.unfinished():
            self.submit(entry["id"], undo)

    def _work(self, line):
        while True:
            entry_id, undo = line.get()
            try:
                if undo:
                    self._run_undo(entry_id)
                else:
                    self._run_entry(entry_id)
            except Exception as exc:
                self._log(f"activity {entry_id}: crashed: {exc}\n{traceback.format_exc()}")
                field = "undo_state" if undo else "state"
                self._store.update(entry_id, **{field: FAILED}, error="Something went wrong inside Magpie. Try again.",
                                   action="retry")

    def _run_entry(self, entry_id):
        entry = self._store.get(entry_id)
        if entry is None or entry["state"] in FINISHED:
            return
        self._store.update(entry_id, state=RUNNING, error="", action="")
        self._log(f"activity {entry_id}: running {entry['kind']} {entry['request']}")

        def report(done=None, undo=None):
            fields = {}
            if done is not None:
                fields["done"] = done
            if undo is not None:
                fields["undo"] = undo
            self._store.update(entry_id, **fields)

        outcome = self._run(entry, report)
        error = outcome.get("error") or ""
        undo = outcome.get("undo")
        results = {**(entry["results"] or {}), **(outcome.get("results") or {})}
        done = sum(1 for r in results.values() if r.get("ok") or r.get("deleted"))
        self._store.update(entry_id, state=FAILED if error else DONE, error=error, action=outcome.get("action") or "",
                           results=results, undo=undo, done=entry["total"] if not error else done,
                           undo_state="ready" if undo and entry["kind"] in UNDOABLE else "")
        self._log(f"activity {entry_id}: {'failed: ' + error if error else 'done'}")

    def _run_undo(self, entry_id):
        entry = self._store.get(entry_id)
        if entry is None or entry["undo_state"] in ("", DONE):
            return
        self._store.update(entry_id, undo_state=RUNNING)
        self._log(f"activity {entry_id}: undoing {entry['kind']}")
        outcome = self._undo(entry)
        error = outcome.get("error") or ""
        self._store.update(entry_id, undo_state=FAILED if error else DONE, error=error,
                           action=outcome.get("action") or "")
        self._log(f"activity {entry_id}: undo {'failed: ' + error if error else 'done'}")
