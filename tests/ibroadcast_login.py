#!/usr/bin/env python3
"""The iBroadcast login the live tests use: a test account's, never the app's.

It comes from the IBROADCAST_TEST_* environment variables when any of them is
set, and otherwise from .env.test beside the Makefile. .env.test.example lists
the variables.

make ibroadcast-test-login runs this file: iBroadcast's login-code flow, which
writes .env.test.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import magpie_ibroadcast  # noqa: E402

ENV_FILE = ROOT / ".env.test"
PREFIX = "IBROADCAST_TEST_"
FIELDS = ("access_token", "refresh_token", "token_type", "scope", "expires_at")
EXPECTED_ID = PREFIX + "EXPECTED_USER_ID"
SETUP = "make ibroadcast-test-login"
# A login with less than this left is renewed before the tests start, so that
# no test server's copy ever needs renewing.
FRESH_FOR = 45 * 60


class LoginError(AssertionError):
    """The tests have no usable login. The message says what to do."""


def _file_values():
    try:
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {}
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return {name.strip(): value.strip().strip("\"'") for name, value in pairs}


def _save(token, expected_id):
    """Written beside .env.test and moved over it, so a renewed login is never
    left half saved. Readable by this user only."""
    scope = token.get("scope") or ""
    scope = scope if isinstance(scope, str) else " ".join(scope)
    values = dict(token, scope=f'"{scope}"')        # quoted, so a shell can read the file too
    text = f"# Written by {SETUP}. A test account's login: never commit it.\n" + "".join(
        f"{PREFIX}{field.upper()}={values.get(field, '')}\n" for field in FIELDS)
    fd, partial = tempfile.mkstemp(dir=ENV_FILE.parent, prefix=ENV_FILE.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + f"{EXPECTED_ID}={expected_id}\n")
        os.replace(partial, ENV_FILE)
    finally:
        Path(partial).unlink(missing_ok=True)


def _valid_id(value):
    return value.isascii() and value.isdecimal() and not value.startswith("0")


def _account(token, expected_id=None):
    """Only status may be requested until the account is verified."""
    try:
        status = magpie_ibroadcast.api("status", token)
    except (magpie_ibroadcast.IBroadcastError, AttributeError, OSError) as exc:
        raise LoginError("Could not verify the test account with iBroadcast status.") from exc
    user = status.get("user") if isinstance(status, dict) else None
    user_id = str(user.get("id")) if isinstance(user, dict) else ""
    if not _valid_id(user_id):
        raise LoginError("iBroadcast status did not identify the test account.")
    if expected_id is not None and user_id != expected_id:
        raise LoginError(f"iBroadcast identified account {user_id}; the approved test account is {expected_id}.")
    return user


def load(renew=True):
    """The test account's token, with at least FRESH_FOR seconds left.

    A login from .env.test is renewed into .env.test when it has less. One from
    the environment is never renewed, because the renewed login could not be
    saved back. Both paths verify the access token with iBroadcast status."""
    from_environment = any(PREFIX + field.upper() in os.environ for field in FIELDS) or EXPECTED_ID in os.environ
    values = os.environ if from_environment else _file_values()
    source = "the environment" if from_environment else ENV_FILE.name
    token = {field: values.get(PREFIX + field.upper(), "") for field in FIELDS}
    required = ("access_token", "expires_at") if from_environment else ("access_token", "refresh_token", "expires_at")
    missing = [PREFIX + field.upper() for field in required if not token[field]]
    if missing:
        fix = f"Unset the {PREFIX}* variables or set them all. To set up {ENV_FILE.name}, run" \
            if from_environment else "Run"
        raise LoginError(f"The live iBroadcast tests have no test login: {', '.join(missing)} not found in "
                         f"{source}. {fix}: {SETUP}")
    expected_id = values.get(EXPECTED_ID, "").strip()
    if not _valid_id(expected_id):
        raise LoginError(f"Set {EXPECTED_ID} in {source} to the previously approved test account ID.")
    try:
        token["expires_at"] = float(token["expires_at"])
    except ValueError:
        raise LoginError(f"{PREFIX}EXPIRES_AT in {source} isn't a number. Run: {SETUP}") from None
    token["token_type"] = token["token_type"] or "Bearer"
    if renew and token["expires_at"] - time.time() < FRESH_FOR:
        if from_environment:
            raise LoginError(f"The test login in the environment expires within {FRESH_FOR // 60} minutes, and a login "
                             f"from the environment is never renewed. Set a newer one, or unset the {PREFIX}* "
                             f"variables and run: {SETUP}")
        try:
            token = magpie_ibroadcast.refresh_token(token)
        except magpie_ibroadcast.IBroadcastError as exc:
            raise LoginError(f"The test login in {ENV_FILE.name} couldn't be renewed: {exc} Run: {SETUP}") from None
        # A rotated refresh token can invalidate its predecessor. Retain it even
        # if status is temporarily unavailable, always with the original approval.
        _save(token, expected_id)
    _account(token, expected_id)
    return token


def _approved_token(total_seconds=900):
    """Wait for a code to be approved, getting a fresh one when one expires."""
    give_up_at = time.time() + total_seconds
    while time.time() < give_up_at:
        device = magpie_ibroadcast.request_device_code()
        print("\nSign in to iBroadcast as the TEST account, then approve this code:")
        print(f"  {magpie_ibroadcast._with_scheme(device.get('verification_uri'))}   code: {device.get('user_code')}")
        print("Use a private window if your browser is signed in to your own account.")
        interval = max(int(device.get("interval", 5)), 1)
        code_dies_at = time.time() + int(device.get("expires_in", 180))
        while time.time() < min(code_dies_at, give_up_at):
            result = magpie_ibroadcast.exchange_device_code(device["device_code"])
            if result == "expired":
                break
            if result != "pending":
                return result
            time.sleep(interval)
    return None


def setup():
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(name, None)
    token = _approved_token()
    if token is None:
        print("\nNo approval in time. Nothing was saved.")
        return 1
    user = _account(token, _file_values().get(EXPECTED_ID))
    account = ", ".join(f"{key} {user[key]}" for key in ("email_address", "email", "username", "id") if user.get(key))
    print(f"\nApproved by this iBroadcast account: {account or 'iBroadcast named no account'}")
    print("The tests delete songs for good, which empties this account's whole iBroadcast trash.")
    try:
        answer = input("Is this the test account? Type yes to save it: ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "yes":
        print("Nothing was saved.")
        return 1
    _save(token, str(user["id"]))
    print(f"Saved to {ENV_FILE}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(setup())
    except KeyboardInterrupt:
        print("\nCancelled. Nothing was saved.")
        sys.exit(1)
    except (magpie_ibroadcast.IBroadcastError, LoginError) as exc:
        print(f"\n{exc} Nothing was saved.")
        sys.exit(1)
