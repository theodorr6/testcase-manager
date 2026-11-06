"""User data access (spec.md §3, §8). No FastAPI imports (spec.md §5)."""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password, validate_password, verify_password
from app.models.user import User

# Hashed once at import. When the username is unknown we still pay the full
# argon2 cost so response timing does not reveal which usernames exist.
_DUMMY_HASH = hash_password("timing-equalizer-not-a-real-password")


class DuplicateUsernameError(ValueError):
    """A user with this username already exists (case-insensitive)."""


class InsufficientAdminsError(ValueError):
    """A refused change that would remove admin access the app depends on.

    Both spec.md §8 rules funnel here: an admin cannot demote or deactivate
    themselves, and the last active admin cannot be demoted or deactivated at
    all. The raised message is what the page shows.
    """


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
    validate_password(password)
    username = username.lower()
    if existing := _existing_username(db, username):
        raise DuplicateUsernameError(existing.username)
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


def list_all(db: Session) -> Sequence[User]:
    """Every user, active first, then by username (iteration 8b, section 3)."""
    stmt = select(User).order_by(User.is_active.desc(), func.lower(User.username))
    return db.execute(stmt).scalars().all()


def _existing_username(db: Session, username: str, exclude_id: int | None = None) -> User | None:
    """The row whose username matches case-insensitively, or None.

    The database's unique constraint is case-sensitive and would not catch
    "Alice" vs "alice"; the check belongs here so callers get a domain error,
    never an IntegrityError (the same reason as iteration 8a's lists).
    """
    stmt = select(User).where(func.lower(User.username) == username.lower())
    if exclude_id is not None:
        stmt = stmt.where(User.id != exclude_id)
    return db.execute(stmt).scalars().first()


def _active_admin_count(db: Session) -> int:
    # At the moment of the change, inside this transaction: a count taken
    # earlier can be stale (iteration 8b, section 1).
    stmt = (
        select(func.count())
        .select_from(User)
        .where(User.is_admin.is_(True), User.is_active.is_(True))
    )
    return int(db.scalar(stmt) or 0)


def update_user(
    db: Session,
    user: User,
    *,
    username: str,
    full_name: str,
    is_admin: bool,
    actor: User,
) -> User:
    username = username.lower()
    if user.is_admin and not is_admin:
        _ensure_demotion_allowed(db, user, actor)
    if existing := _existing_username(db, username, exclude_id=user.id):
        raise DuplicateUsernameError(existing.username)
    user.username = username
    user.full_name = full_name
    user.is_admin = is_admin
    db.commit()
    db.refresh(user)
    return user


def set_password(db: Session, user: User, *, password: str) -> User:
    validate_password(password)
    user.password_hash = hash_password(password)
    db.commit()
    db.refresh(user)
    return user


def set_active(db: Session, user: User, *, is_active: bool, actor: User) -> User:
    if not is_active:
        _ensure_deactivation_allowed(db, user, actor)
    user.is_active = is_active
    db.commit()
    db.refresh(user)
    return user


def _ensure_demotion_allowed(db: Session, user: User, actor: User) -> None:
    if user.id == actor.id:
        raise InsufficientAdminsError("You cannot demote or deactivate yourself.")
    if user.is_active and _active_admin_count(db) == 1:
        raise InsufficientAdminsError("The last active admin cannot be demoted or deactivated.")


def _ensure_deactivation_allowed(db: Session, user: User, actor: User) -> None:
    if user.id == actor.id:
        raise InsufficientAdminsError("You cannot demote or deactivate yourself.")
    if user.is_admin and _active_admin_count(db) == 1:
        raise InsufficientAdminsError("The last active admin cannot be demoted or deactivated.")
