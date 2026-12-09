"""Both cleanup paths must own the shared trash until permanent deletion finishes."""

from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import test_jobs
import test_library


class TrashCleanupTests(unittest.TestCase):

    def test_other_workers_cannot_enter_during_either_delete(self):
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "trash.sqlite3"
            with (patch.object(test_jobs, "TRASH_LOCK", lock),
                  closing(sqlite3.connect(lock, timeout=0)) as contender,
                  patch.object(test_jobs, "verified_login", {"access_token": "fixture"}),
                  patch.object(test_jobs, "ib_tracks", return_value=[123]),
                  patch.object(test_library, "remote", return_value={"trashed": True})):

                def observe_delete(ids, token):
                    # A separate SQLite writer attempts the same operation as a
                    # competing worker, exactly when this cleanup would delete.
                    with self.assertRaises(sqlite3.OperationalError) as caught:
                        contender.execute("BEGIN IMMEDIATE")
                    self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)

                for cleanup, key in ((test_jobs.ib_delete, "fixture"), (test_library.delete_track, 123)):
                    with (self.subTest(cleanup=cleanup.__name__),
                          patch.object(test_jobs.magpie_ibroadcast, "delete_tracks", side_effect=observe_delete) as delete):
                        with redirect_stdout(io.StringIO()):
                            cleanup(key)
                        delete.assert_called_once_with([123], {"access_token": "fixture"})
                        contender.execute("BEGIN IMMEDIATE")  # released after cleanup
                        contender.rollback()
