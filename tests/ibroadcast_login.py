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
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import magpie_ibroadcast  # noqa: E402

ENV_FILE = ROOT / ".env.test"
PREFIX = "IBROADCAST_TEST_"
FIELDS = ("access_token", "refresh_token", "token_type", "scope", "expires_at")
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


def _save(token):
    """Written beside .env.test and moved over it, so a renewed login is never
    left half saved. Readable by this user only."""
    scope = token.get("scope") or ""
    scope = scope if isinstance(scope, str) else " ".join(scope)
    values = dict(token, scope=f'"{scope}"')        # quoted, so a shell can read the file too
    text = f"# Written by {SETUP}. A test account's login: never commit it.\n" + "".join(
        f"{PREFIX}{field.upper()}={values.get(field, '')}\n" for field in FIELDS)
    partial = ENV_FILE.with_name(ENV_FILE.name + ".partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(partial, ENV_FILE)


def load(renew=True):
    """The test account's token, with at least FRESH_FOR seconds left.

    A login from .env.test is renewed into .env.test when it has less. One from
    the environment is never renewed, because the renewed login could not be
    saved back. renew=False only reads."""
    from_environment = any(os.environ.get(PREFIX + field.upper()) for field in FIELDS)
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
    try:
        token["expires_at"] = float(token["expires_at"])
    except ValueError:
        raise LoginError(f"{PREFIX}EXPIRES_AT in {source} isn't a number. Run: {SETUP}") from None
    token["token_type"] = token["token_type"] or "Bearer"
    if not renew or token["expires_at"] - time.time() >= FRESH_FOR:
        return token
    if from_environment:
        raise LoginError(f"The test login in the environment expires within {FRESH_FOR // 60} minutes, and a login "
                         f"from the environment is never renewed. Set a newer one, or unset the {PREFIX}* "
                         f"variables and run: {SETUP}")
    try:
        token = magpie_ibroadcast.refresh_token(token)
    except magpie_ibroadcast.IBroadcastError as exc:
        raise LoginError(f"The test login in {ENV_FILE.name} couldn't be renewed: {exc} Run: {SETUP}") from None
    _save(token)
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
    user = magpie_ibroadcast.api("status", token).get("user") or {}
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
    _save(token)
    print(f"Saved to {ENV_FILE}.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(setup())
    except KeyboardInterrupt:
        print("\nCancelled. Nothing was saved.")
        sys.exit(1)
    except magpie_ibroadcast.IBroadcastError as exc:
        print(f"\n{exc} Nothing was saved.")
        sys.exit(1)
