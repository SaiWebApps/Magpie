#!/usr/bin/env python3
"""The live tests' iBroadcast login, given through the environment."""

import os
import unittest
from pathlib import Path
from unittest import mock

import ibroadcast_login
import magpie_ibroadcast
from test_jobs import ib_token

NO_FILE = Path(__file__).resolve().parent / "no-such-env-file"


def as_variables(token):
    return {ibroadcast_login.PREFIX + field.upper(): str(token.get(field, "")) for field in ibroadcast_login.FIELDS}


class EnvironmentLoginTests(unittest.TestCase):

    def test_the_environment_alone_signs_in(self):
        given = ib_token()
        with mock.patch.dict(os.environ, as_variables(given)), mock.patch.object(ibroadcast_login, "ENV_FILE", NO_FILE):
            token = ibroadcast_login.load(renew=False)
        self.assertTrue(magpie_ibroadcast.api("status", token).get("user"))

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
