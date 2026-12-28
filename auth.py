"""Password hashing, session tokens and login throttling."""
import hashlib
import hmac
import secrets
import threading
import time

SESSION_DAYS = 30
MAX_FAILURES = 10
FAILURE_WINDOW = 15 * 60

_failures = {}
_hashing = threading.Semaphore(4)  # each hash uses 32 MB, so limit how many run at once
_lock = threading.Lock()


def _scrypt(password, salt):
    with _hashing:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024 * 1024)


def hash_password(password):
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


_UNKNOWN_USER = f"{'00' * 16}${'00' * 64}"


def check_password(password, stored):
    """Pass stored=None for an unknown user: it takes as long, so timing reveals nothing."""
    salt, digest = (stored or _UNKNOWN_USER).split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(digest))


def new_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    """Only this is stored, so a copy of the database cannot be used to log in."""
    return hashlib.sha256(token.encode()).hexdigest()


def too_many_failures(username):
    cutoff = time.time() - FAILURE_WINDOW
    with _lock:
        for name in list(_failures):
            _failures[name] = [t for t in _failures[name] if t > cutoff]
            if not _failures[name]:
                del _failures[name]
        return len(_failures.get(username.lower(), [])) >= MAX_FAILURES


def record_failure(username):
    with _lock:
        _failures.setdefault(username.lower(), []).append(time.time())


def clear_failures(username):
    with _lock:
        _failures.pop(username.lower(), None)
