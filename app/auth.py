"""Login with a stored password hash.

- First start: the admin password is APP_PASSWORD if set, otherwise "admin".
- That initial password must be changed at the first login; until then every
  page redirects to the change-password form.
- Sessions are HMAC-signed cookies. The signature includes a fingerprint of the
  current password hash, so changing the password logs out every other session.
- RESET_ADMIN_PASSWORD=1 resets to the initial password on start (lockout fix).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

from . import db
from .config import settings

DEFAULT_PASSWORD = "admin"
COOKIE = "deals_session"
SESSION_SECONDS = 30 * 24 * 3600
MIN_LENGTH = 8
_ITERATIONS = 310_000

_fail_lock = threading.Lock()
_failures: dict[str, list[float]] = {}
MAX_FAILURES = 10
FAIL_WINDOW = 15 * 60


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _ITERATIONS).hex()
    return f"pbkdf2_sha256${_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations)).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(check, digest)


def init() -> None:
    """Seed the admin password on first start (or when a reset is asked for)."""
    if not db.get_meta("secret_key"):
        db.set_meta("secret_key", secrets.token_hex(32))
    if db.get_meta("admin_password_hash") and not settings.reset_admin_password:
        return
    initial = settings.app_password or DEFAULT_PASSWORD
    db.set_meta("admin_password_hash", hash_password(initial))
    db.set_meta("must_change_password", "1")


def must_change() -> bool:
    return db.get_meta("must_change_password") == "1"


def check_login(username: str, password: str) -> bool:
    stored = db.get_meta("admin_password_hash") or ""
    user_ok = hmac.compare_digest(username.strip().lower(), settings.app_user.lower())
    return verify_password(password, stored) and user_ok


def set_password(new: str) -> None:
    db.set_meta("admin_password_hash", hash_password(new))
    db.set_meta("must_change_password", "0")


def password_problem(current: str, new: str, confirm: str) -> str | None:
    if not verify_password(current, db.get_meta("admin_password_hash") or ""):
        return "Current password is wrong."
    if new != confirm:
        return "The two new passwords don't match."
    if len(new) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if new == current:
        return "The new password has to be different."
    if new.lower() in {DEFAULT_PASSWORD, "password", "12345678", settings.app_user.lower()}:
        return "That one's on every hacker's first-try list. Pick something else."
    return None


# --------------------------------------------------------------- sessions
def _fingerprint() -> str:
    return hashlib.sha256((db.get_meta("admin_password_hash") or "").encode()).hexdigest()[:16]


def _sign(payload: str) -> str:
    key = (db.get_meta("secret_key") or "").encode()
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def make_session() -> str:
    payload = f"{settings.app_user}|{int(time.time()) + SESSION_SECONDS}|{_fingerprint()}"
    return f"{payload}|{_sign(payload)}"


def valid_session(cookie: str | None) -> bool:
    if not cookie or cookie.count("|") != 3:
        return False
    payload, _, sig = cookie.rpartition("|")
    if not hmac.compare_digest(sig, _sign(payload)):
        return False
    user, expires, fp = payload.split("|")
    try:
        if int(expires) < time.time():
            return False
    except ValueError:
        return False
    return user == settings.app_user and hmac.compare_digest(fp, _fingerprint())


# --------------------------------------------------------------- brute force
def too_many_failures(ip: str) -> bool:
    now = time.time()
    with _fail_lock:
        recent = [t for t in _failures.get(ip, []) if now - t < FAIL_WINDOW]
        _failures[ip] = recent
        return len(recent) >= MAX_FAILURES


def record_failure(ip: str) -> None:
    with _fail_lock:
        _failures.setdefault(ip, []).append(time.time())


def clear_failures(ip: str) -> None:
    with _fail_lock:
        _failures.pop(ip, None)
