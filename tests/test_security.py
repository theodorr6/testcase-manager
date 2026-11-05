"""Unit tests for the password and CSRF helpers (spec.md §8)."""

from app.core.security import generate_csrf_token, hash_password, tokens_match, verify_password


def test_hash_password_differs_from_input_and_salts() -> None:
    first = hash_password("hunter2")
    second = hash_password("hunter2")
    assert first != "hunter2"
    # argon2 salts: two hashes of the same password must differ.
    assert first != second
    # yet both still verify.
    assert verify_password(first, "hunter2") is True
    assert verify_password(second, "hunter2") is True


def test_verify_password_accepts_correct_rejects_wrong() -> None:
    hashed = hash_password("s3cret-value")
    assert verify_password(hashed, "s3cret-value") is True
    assert verify_password(hashed, "s3cret-value-1") is False


def test_verify_password_malformed_hash_returns_false() -> None:
    assert verify_password("not-a-valid-argon2-hash", "anything") is False


def test_tokens_match() -> None:
    token = generate_csrf_token()
    assert tokens_match(token, token) is True
    assert tokens_match(token, "different-value") is False
    assert tokens_match(None, token) is False
    assert tokens_match(token, None) is False
    assert tokens_match(None, None) is False
