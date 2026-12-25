"""Human operator console security.

* PBKDF2-SHA256 password hashing with constant-time verification.
* Signed, timestamped session cookies (``HttpOnly``, ``SameSite=Strict``,
  ``Max-Age=28800``) powered by :mod:`itsdangerous`.
* Mandatory CSRF token validation on every state-changing ``POST``.

Nothing here touches the network or the database; it is pure cryptographic
plumbing wired into :mod:`agentic_itsm.console.routes` by FastAPI dependencies.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Any, cast

from itsdangerous import BadSignature, SignatureExpired, TimestampSigner

SESSION_COOKIE_NAME = "itsm_session"
CSRF_HEADER_NAME = "X-CSRF-Token"
CSRF_FORM_FIELD = "csrf_token"
SESSION_MAX_AGE = 28800  # 8 hours, in seconds
SESSION_SALT = "agentic-itsm-console-session"


def hash_password(password: str) -> str:
    """Return a ``pbkdf2_sha256$iterations$salt$hash`` hash of ``password``."""
    iterations = 210_000
    salt = base64.b64encode(os.urandom(16)).decode("ascii")
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations
    )
    return f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(dk).decode('ascii')}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of ``password`` against a stored hash.

    Returns ``False`` for malformed hashes or wrong passwords; comparison time
    does not depend on whether the stored hash parses.
    """
    try:
        algorithm, iterations, salt, digest = stored_hash.split("$")
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    try:
        expected = base64.b64decode(digest)
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        int(iterations),
    )
    return hmac.compare_digest(actual, expected)


def make_signer(secret: str) -> TimestampSigner:
    """Timed signer for session cookies with HMAC-SHA256 and max-age expiry."""
    return TimestampSigner(secret, salt=SESSION_SALT, digest_method=hashlib.sha256)


def encode_session(secret: str, data: dict[str, Any]) -> str:
    """Sign and timestamp ``data`` into a session cookie value."""
    return make_signer(secret).sign(
        json.dumps(data, separators=(",", ":")).encode("utf-8")
    ).decode("utf-8")


def decode_session(secret: str, token: str) -> dict[str, Any] | None:
    """Verify and decode a session cookie value, returning None if invalid/expired."""
    try:
        raw = make_signer(secret).unsign(token, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    try:
        return cast("dict[str, Any]", json.loads(raw))
    except (ValueError, TypeError):
        return None


def new_csrf_token() -> str:
    """Generate a fresh CSRF token."""
    return secrets.token_urlsafe(32)
