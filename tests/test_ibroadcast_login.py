#!/usr/bin/env python3
"""The live tests' iBroadcast login, given through the environment."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import ibroadcast_login
import magpie_ibroadcast
import run as runner
import test_jobs
from test_jobs import ib_token

NO_FILE = Path(__file__).resolve().parent / "no-such-env-file"


def as_variables(token):
    return {ibroadcast_login.PREFIX + field.upper(): str(token.get(field, "")) for field in ibroadcast_login.FIELDS}


def approved_user_id():
    if ibroadcast_login.EXPECTED_ID in os.environ:
        return os.environ[ibroadcast_login.EXPECTED_ID]
    return ibroadcast_login._file_values()[ibroadcast_login.EXPECTED_ID]


class EnvironmentLoginTests(unittest.TestCase):

    def test_the_environment_alone_signs_in(self):
        given = ib_token()
        variables = as_variables(given)
        expected_id = approved_user_id()
        variables[ibroadcast_login.EXPECTED_ID] = expected_id
        with mock.patch.dict(os.environ, variables), mock.patch.object(ibroadcast_login, "ENV_FILE", NO_FILE):
            token = ibroadcast_login.load(renew=False)
        self.assertTrue(token["access_token"] == given["access_token"])
        print(f"Verified live iBroadcast test account {expected_id}.")

    def test_live_wrong_expected_id_stops_before_music(self):
        variables = as_variables(ib_token())
        approved_id = approved_user_id()
        wrong_id = approved_id + "0"
        variables[ibroadcast_login.EXPECTED_ID] = wrong_id
        real_request = magpie_ibroadcast._request
        status_url = magpie_ibroadcast.API_URL + "status"
        requests = []

        def status_only(url, **kwargs):
            requests.append(url)
            self.assertEqual(url, status_url, "blocked a non-status request before sending it")
            self.assertEqual(json.loads(kwargs["data"])["mode"], "status")
            return real_request(url, **kwargs)

        # Re-enter the single-test runner with an empty credential cache.
        # Only the in-memory expectation changes. Forward the actual status reply.
        with (mock.patch.dict(os.environ, variables),
              mock.patch.object(test_jobs, "verified_login", {}),
              mock.patch.object(magpie_ibroadcast, "_request", new=status_only),
              mock.patch.object(test_jobs, "not_test_songs_in_trash", side_effect=AssertionError("read trash")),
              mock.patch.object(runner, "run_one", side_effect=AssertionError("started test")),
              contextlib.redirect_stdout(io.StringIO()) as output):
            self.assertEqual(runner.one("test_jobs.JobQueueTests"), 1)
            self.assertFalse(test_jobs.verified_login)
        self.assertIn(f"iBroadcast identified account {approved_id}; the approved test account is {wrong_id}.",
                      output.getvalue())
        self.assertEqual(requests, [status_url])
        print(f"Live mismatch: iBroadcast returned {approved_id}, expected {wrong_id}. "
              "Runner stopped after one status request, before library access.")

    def test_a_partial_environment_login_says_what_to_do(self):
        only_one = {ibroadcast_login.PREFIX + "ACCESS_TOKEN": "partial"}
        with mock.patch.dict(os.environ, only_one):
            for name in as_variables({}):
                if name not in only_one:
                    os.environ.pop(name, None)
            with self.assertRaises(ibroadcast_login.LoginError) as caught:
                ibroadcast_login.load(renew=False)
        message = str(caught.exception)
        for words in ("IBROADCAST_TEST_EXPIRES_AT not found in the environment", "Unset the IBROADCAST_TEST_* variables",
                      ibroadcast_login.SETUP):
            self.assertIn(words, message)


class AccountGuardTests(unittest.TestCase):

    def setUp(self):
        self.token = {"access_token": "test-access", "refresh_token": "test-refresh",
                      "expires_at": time.time() + 7200}
        variables = as_variables(self.token)
        variables[ibroadcast_login.EXPECTED_ID] = "42"
        self.enterContext(mock.patch.dict(os.environ, variables, clear=True))
        self.enterContext(mock.patch.object(test_jobs, "verified_login", {}))
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.env_file = Path(folder) / ".env.test"
        self.enterContext(mock.patch.object(ibroadcast_login, "ENV_FILE", self.env_file))

    def assert_runner_stops(self, reply, message, *, status_calls=1):
        """Exercise both real runner entry points. Capture every iBroadcast request
        and fail immediately if the runner proceeds to library access or a test."""
        with (mock.patch.object(magpie_ibroadcast, "_request", return_value=reply) as network,
              mock.patch.object(test_jobs, "not_test_songs_in_trash", side_effect=AssertionError("read trash")) as trash,
              mock.patch.object(runner, "run_one", side_effect=AssertionError("started test")),
              mock.patch.object(runner, "start_front_end", side_effect=AssertionError("started suite"))):
            for entry, args in ((runner.main, ()), (runner.one, ("test_jobs.JobQueueTests",))):
                with self.subTest(entry=entry.__name__), contextlib.redirect_stdout(io.StringIO()) as output:
                    network.reset_mock()
                    self.assertEqual(entry(*args), 1)
                    self.assertIn(message, output.getvalue())
                    trash.assert_not_called()
                    self.assertFalse(test_jobs.verified_login)
                    self.assertEqual([call.args[0] for call in network.call_args_list],
                                     [magpie_ibroadcast.API_URL + "status"] * status_calls)

    def test_wrong_account_stops_before_music(self):
        self.assert_runner_stops((200, b'{"user":{"id":43}}'), "approved test account is 42")

    def test_missing_or_malformed_identity_stops_before_music(self):
        for user in ({}, {"id": None}, {"id": True}, {"id": ""}, []):
            with self.subTest(user=user):
                self.assert_runner_stops((200, json.dumps({"user": user}).encode()), "did not identify")

    def test_unavailable_or_rejected_status_stops_before_music(self):
        for status in (401, 503):
            with self.subTest(status=status):
                self.assert_runner_stops((status, b"{}"), "Could not verify")

    def test_missing_approval_stops_before_any_request(self):
        del os.environ[ibroadcast_login.EXPECTED_ID]
        self.assert_runner_stops((200, b'{"user":{"id":42}}'), ibroadcast_login.EXPECTED_ID, status_calls=0)

    def test_renewal_keeps_the_approved_id_and_checks_the_new_token(self):
        os.environ.clear()
        expired = dict(self.token, expires_at=0)
        ibroadcast_login._save(expired, "42")
        renewed = dict(self.token, access_token="renewed")
        with (mock.patch.object(magpie_ibroadcast, "refresh_token", return_value=renewed),
              mock.patch.object(magpie_ibroadcast, "api", return_value={"user": {"id": 43}}) as status):
            with self.assertRaisesRegex(ibroadcast_login.LoginError, "approved test account is 42"):
                ibroadcast_login.load()
            status.assert_called_once_with("status", renewed)
        self.assertEqual(ibroadcast_login._file_values()[ibroadcast_login.EXPECTED_ID], "42")
        with mock.patch.object(magpie_ibroadcast, "api", return_value={"user": {"id": "42"}}):
            self.assertEqual(ibroadcast_login.load()["access_token"], "renewed")

    def test_setup_cannot_replace_an_existing_approval_with_a_different_account(self):
        ibroadcast_login._save(self.token, "42")
        before = self.env_file.read_bytes()
        with (mock.patch.object(ibroadcast_login, "_approved_token", return_value=self.token),
              mock.patch.object(magpie_ibroadcast, "api", return_value={"user": {"id": 43}}),
              self.assertRaisesRegex(ibroadcast_login.LoginError, "approved test account is 42")):
            ibroadcast_login.setup()
        self.assertEqual(self.env_file.read_bytes(), before)

    def test_worker_uses_the_credential_verified_by_the_parent(self):
        runner.prepare(self.token)
        with mock.patch.object(ibroadcast_login, "load", side_effect=AssertionError("read another login")):
            self.assertEqual(ib_token(), self.token)
