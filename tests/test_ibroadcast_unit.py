"""Offline unit tests for iBroadcast client error/token handling and trash-row filtering."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import magpie_ibroadcast
import magpie_library


class DecodeTracksTrashFilterTests(unittest.TestCase):

    def test_decode_tracks_skips_explicitly_trashed_rows_and_keeps_active_rows(self):
        library = {
            "tracks": {
                "map": {"title": 0, "album_id": 1, "trashed": 2, "nested": {"ignored": 0}},
                "101": ["Same Song", 10, True],
                "102": ["Same Song", 10, 1],
                "103": ["Same Song", 10, False],
                "104": ["Other Song", 11, 0],
            }
        }
        decoded = magpie_library.decode_tracks(library)
        self.assertNotIn(101, decoded)
        self.assertNotIn(102, decoded)
        self.assertEqual(set(decoded.keys()), {103, 104})
        self.assertEqual(decoded[103]["title"], "Same Song")
        self.assertEqual(decoded[104]["title"], "Other Song")


class IBroadcastClientUnitTests(unittest.TestCase):

    def test_usable_token_refreshes_expired_token_and_preserves_refresh_token(self):
        with tempfile.TemporaryDirectory() as folder:
            token_path = Path(folder) / "token.json"
            expired = {
                "access_token": "old-access",
                "refresh_token": "keep-this-refresh",
                "token_type": "Bearer",
                "expires_at": time.time() - 10,
            }
            with patch.object(magpie_ibroadcast, "TOKEN_PATH", token_path), \
                 patch.object(magpie_ibroadcast, "_json_request",
                              return_value=(200, {"access_token": "fresh-access", "expires_in": 3600})) as req:
                magpie_ibroadcast.save_token(expired)
                token = magpie_ibroadcast.usable_token()
                self.assertEqual(token["access_token"], "fresh-access")
                self.assertEqual(token["refresh_token"], "keep-this-refresh")
                self.assertGreater(token["expires_at"], time.time() + 3000)
                req.assert_called_once()
                saved = magpie_ibroadcast.load_token()
                self.assertEqual(saved["access_token"], "fresh-access")
                self.assertEqual(saved["refresh_token"], "keep-this-refresh")

    def test_usable_token_raises_expired_when_refresh_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            token_path = Path(folder) / "token.json"
            expired = {
                "access_token": "old-access",
                "refresh_token": "bad-refresh",
                "expires_at": time.time() - 10,
            }
            with patch.object(magpie_ibroadcast, "TOKEN_PATH", token_path), \
                 patch.object(magpie_ibroadcast, "_json_request",
                              return_value=(401, {"error": "invalid_grant", "error_description": "revoked"})):
                magpie_ibroadcast.save_token(expired)
                with self.assertRaises(magpie_ibroadcast.IBroadcastError) as caught:
                    magpie_ibroadcast.usable_token()
                self.assertEqual(str(caught.exception), magpie_ibroadcast.EXPIRED)
                self.assertEqual(caught.exception.action, "connect_ibroadcast")

    def test_describe_failure_maps_http_statuses_and_strips_html(self):
        cases = [
            (401, "<html><body><b>Unauthorized</b></body></html>", magpie_ibroadcast.EXPIRED, "connect_ibroadcast"),
            (403, {"message": "forbidden"}, magpie_ibroadcast.NO_PERMISSION, "connect_ibroadcast"),
            (413, b"too big", magpie_ibroadcast.TOO_LARGE, "none"),
            (429, "slow down", magpie_ibroadcast.BUSY, "retry"),
            (503, "maintenance", magpie_ibroadcast.BUSY, "retry"),
            (400, "bad request", magpie_ibroadcast.REFUSED, "retry"),
        ]
        for status, body, expected_msg, expected_action in cases:
            with self.subTest(status=status):
                err = magpie_ibroadcast._describe_failure("https://api.ibroadcast.com/", status, body)
                self.assertEqual(str(err), expected_msg)
                self.assertEqual(err.action, expected_action)
                self.assertNotIn("<html>", err.detail)

    def test_exchange_device_code_handles_pending_expired_and_error(self):
        with patch.object(magpie_ibroadcast, "_json_request", return_value=(400, {"error": "authorization_pending"})):
            self.assertEqual(magpie_ibroadcast.exchange_device_code("code"), "pending")
        for err_code in ("expired_token", "invalid_grant"):
            with patch.object(magpie_ibroadcast, "_json_request", return_value=(400, {"error": err_code})):
                self.assertEqual(magpie_ibroadcast.exchange_device_code("code"), "expired")
        with patch.object(magpie_ibroadcast, "_json_request", return_value=(400, {"error": "access_denied"})):
            with self.assertRaises(magpie_ibroadcast.IBroadcastError) as caught:
                magpie_ibroadcast.exchange_device_code("code")
            self.assertEqual(caught.exception.action, "connect_ibroadcast")

    def test_api_raises_on_result_false_and_http_401(self):
        token = {"access_token": "tok", "token_type": "Bearer"}
        with patch.object(magpie_ibroadcast, "_json_request", return_value=(401, {"error": "expired"})):
            with self.assertRaises(magpie_ibroadcast.IBroadcastError) as caught:
                magpie_ibroadcast.api("status", token)
            self.assertEqual(caught.exception.action, "connect_ibroadcast")
        with patch.object(magpie_ibroadcast, "_json_request", return_value=(200, {"result": False, "message": "nope"})):
            with self.assertRaises(magpie_ibroadcast.IBroadcastError) as caught:
                magpie_ibroadcast.api("status", token)
            self.assertEqual(str(caught.exception), magpie_ibroadcast.REFUSED)
