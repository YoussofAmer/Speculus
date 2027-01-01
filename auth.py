"""Password hashing, session tokens, recovery codes and login throttling."""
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


_CODE_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # 32, without I, L, O and U, which are easy to misread


def new_recovery_code():
    """Such as "7K2M-9QXR-...": 100 random bits, far too many to guess."""
    return "-".join("".join(secrets.choice(_CODE_LETTERS) for _ in range(4)) for _ in range(5))


def recovery_hash(code):
    """Only this is stored. Spaces, hyphens, small letters and misread letters do not matter."""
    plain = "".join(ch for ch in code.upper() if ch.isalnum()).translate(str.maketrans("OIL", "011"))
    return token_hash(plain)


def start_attempt(username):
    """Counts one attempt to log in, before its password is checked, so that many at once are limited too.

    False if there were too many. A successful login clears the count.
    """
    now = time.time()
    with _lock:
        for name in list(_failures):
            _failures[name] = [t for t in _failures[name] if t > now - FAILURE_WINDOW]
            if not _failures[name]:
                del _failures[name]
        recent = _failures.setdefault(username.lower(), [])
        if len(recent) >= MAX_FAILURES:
            return False
        recent.append(now)
        return True


_counts = {}  # (what, who) -> [when the period began, how many]


def allow(what, who, limit, seconds):
    """Counts one use of something by someone. False if that is over the limit for this period."""
    now = time.time()
    with _lock:
        if len(_counts) > 50_000:
            for key in [k for k, (began, _) in _counts.items() if now - began > 900]:
                del _counts[key]
        count = _counts.setdefault((what, who), [now, 0])
        if now - count[0] > seconds:
            count[:] = [now, 0]
        count[1] += 1
        return count[1] <= limit


def clear_failures(username):
    with _lock:
        _failures.pop(username.lower(), None)
