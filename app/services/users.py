"""User data access (spec.md §3, §8). No FastAPI imports (spec.md §5)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models.user import User

# Hashed once at import. When the username is unknown we still pay the full
# argon2 cost so response timing does not reveal which usernames exist.
_DUMMY_HASH = hash_password("timing-equalizer-not-a-real-password")


def get_by_username(db: Session, username: str) -> User | None:
    # Usernames are stored lowercase, so lookups must be too.
    return db.execute(select(User).where(User.username == username.lower())).scalar_one_or_none()


def get_by_id(db: Session, user_id: int) -> User | None:
    return db.get(User, user_id)


def authenticate(db: Session, username: str, password: str) -> User | None:
    """Return the user only if the account exists, is active and the password verifies.

    Returns None in every other case, without distinguishing the reasons:
    the failure modes must not be observable from outside (spec.md §8).
    """
    user = get_by_username(db, username)
    if user is None:
        verify_password(_DUMMY_HASH, password)
        return None
    # Verify before testing is_active: short-circuiting would let a
    # deactivated account fail faster than an unknown username, reopening the
    # enumeration leak the dummy hash exists to close.
    password_ok = verify_password(user.password_hash, password)
    if not user.is_active or not password_ok:
        return None
    return user


def create_user(
    db: Session, username: str, full_name: str, password: str, is_admin: bool = False
) -> User:
    user = User(
        username=username,
        full_name=full_name,
        password_hash=hash_password(password),
        is_admin=is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
