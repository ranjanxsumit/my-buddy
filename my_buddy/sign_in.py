"""Sign-in and key storage. The key lives only in Windows Credential Manager."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import cursor_sdk
import keyring

_SERVICE = "My Buddy"
_ACCOUNT = "cursor-api-key"
_TIMEOUT_SECONDS = 300

_process: subprocess.Popen | None = None


class SignInError(Exception):
    pass


def load_key() -> str | None:
    """Return the saved key, or None if there is none or it has expired."""
    raw = keyring.get_password(_SERVICE, _ACCOUNT)
    if not raw:
        return None
    try:
        saved = json.loads(raw)
    except json.JSONDecodeError:
        return None
    expires = saved.get("expiresAtMs")
    if expires and expires <= time.time() * 1000:
        return None
    return saved.get("apiKey") or None


def save_key(api_key: str, expires_at_ms: int | None = None) -> None:
    value = json.dumps({"apiKey": api_key.strip(), "expiresAtMs": expires_at_ms})
    keyring.set_password(_SERVICE, _ACCOUNT, value)


def forget_key() -> None:
    try:
        keyring.delete_password(_SERVICE, _ACCOUNT)
    except keyring.errors.PasswordDeleteError:
        pass


def browser_sign_in() -> None:
    """Open the Cursor sign-in page and wait for the user. Blocks; use a thread."""
    global _process
    bridge = Path(cursor_sdk.__file__).parent / "_vendor" / "bridge"
    node = bridge / "bin" / "node.exe"
    sdk = bridge / "node_modules" / "@cursor" / "sdk" / "dist" / "esm" / "index.js"
    if not node.exists() or not sdk.exists():
        raise SignInError("Browser sign-in is not available in this SDK version.")
    cancel_browser_sign_in()
    _process = subprocess.Popen(
        [str(node), str(Path(__file__).with_name("sign_in.mjs")), str(sdk)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    process = _process
    try:
        out, err = process.communicate(timeout=_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise SignInError("Sign-in timed out. Please try again.") from None
    if process.returncode != 0:
        lines = err.strip().splitlines()
        raise SignInError(lines[-1][:300] if lines else "Sign-in was cancelled.")
    try:
        result = json.loads(out)
        save_key(result["apiKey"], result.get("expiresAtMs"))
    except (json.JSONDecodeError, KeyError):
        raise SignInError("Sign-in returned an unexpected reply.") from None


def cancel_browser_sign_in() -> None:
    if _process is not None and _process.poll() is None:
        _process.kill()
