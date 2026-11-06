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

# spec.md §8: length is the only password rule. The check lives here so the
# create form, the set-password form, the services and the CLI all call the
# same code — one rule, one message, no copies to drift.
# 6 is a deliberate choice for a five-person, VPN-only tool — not a security
# recommendation (spec.md §8 and DECISIONS.md say so).
MINIMUM_PASSWORD_LENGTH = 6


class PasswordTooShortError(ValueError):
    """A password shorter than MINIMUM_PASSWORD_LENGTH."""


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        # Both failure modes collapse to False: callers must never be able to
        # tell a wrong password from a malformed hash.
        return False


def validate_password(password: str) -> str:
    """The one place the password length rule (spec.md §8) is enforced.

    Called wherever a password is SET: the two admin forms, create_user and
    set_password. It is never called when VERIFYING a stored hash, so an
    existing short password keeps working — this is a setting rule, not a
    sign-in rule.
    """
    if len(password) < MINIMUM_PASSWORD_LENGTH:
        raise PasswordTooShortError(
            f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters."
        )
    return password


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(a: str | None, b: str | None) -> bool:
    """Constant-time comparison; False if either side is missing."""
    if a is None or b is None:
        return False
    # compare_digest, not ==, so the comparison does not leak timing.
    return secrets.compare_digest(a, b)
