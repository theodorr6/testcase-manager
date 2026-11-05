"""Password hashing and CSRF helpers (spec.md §8).

A plain module on purpose: no FastAPI imports, so it stays usable from the
CLI and a future framework-free API layer.
"""

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

# One hasher for the process: constructing per call is wasteful, and the
# default parameters are what we want — do not tune them.
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        # Both failure modes collapse to False: callers must never be able to
        # tell a wrong password from a malformed hash.
        return False


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(a: str | None, b: str | None) -> bool:
    """Constant-time comparison; False if either side is missing."""
    if a is None or b is None:
        return False
    # compare_digest, not ==, so the comparison does not leak timing.
    return secrets.compare_digest(a, b)
