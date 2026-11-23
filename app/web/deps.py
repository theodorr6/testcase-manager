"""FastAPI dependencies: current user, login/admin gates, CSRF and API tokens.

The two credential kinds stay separate (spec.md §8): the web UI is session
cookies only, the API is bearer tokens only, and each path below reads only
its own."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.security import tokens_match
from app.db.session import get_db
from app.models.user import User
from app.services.api_tokens import find_by_token, touch_last_used


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """Resolve the signed-in user from the database, per request.

    Nothing about the user is cached in the session, so deactivating a user
    takes effect on their next request rather than at cookie expiry (§8).
    """
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        # The session points at a missing or deactivated user: drop it.
        request.session.clear()
        return None
    return user


def require_login(user: User | None = Depends(get_current_user)) -> User:
    if user is None:
        # A dependency cannot return a redirect, so raise it and let FastAPI
        # surface it. 303 makes the browser follow with a GET.
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return user


def require_admin(user: User = Depends(require_login)) -> User:
    # 403, not a redirect: the user is signed in and simply may not see this page.
    if not user.is_admin:
        raise HTTPException(status_code=403)
    return user


def require_api_token(request: Request, db: Session = Depends(get_db)) -> User:
    """Authenticate an `Authorization: Bearer <token>` header (spec.md §8, 21a §4).

    Returns a User exactly as require_login does, so everything downstream —
    created_by, updated_by — works with no special casing. This path never
    reads the session, and require_login never reads Authorization: a route
    accepts exactly one kind of credential (spec.md §7).
    """
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        # Missing or malformed. The WWW-Authenticate header tells a script
        # how to present its credential on retry (21a §4).
        raise HTTPException(
            status_code=401,
            detail="Invalid API token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    row = find_by_token(db, presented.strip())
    user = db.get(User, row.user_id) if row is not None else None
    if row is None or row.revoked_at is not None or user is None or not user.is_active:
        # ONE message for all three: distinguishing them would tell an
        # attacker which tokens exist (21a §4). The header is required on
        # every 401 (RFC 7235), not only the malformed-header one.
        raise HTTPException(
            status_code=401,
            detail="Invalid API token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # At most one write per five minutes per token (21a §4).
    touch_last_used(db, row)
    return user


async def require_csrf(request: Request) -> None:
    """Every state-changing form must carry the session's CSRF token (§8)."""
    form = await request.form()
    if not tokens_match(request.session.get("csrf_token"), form.get("csrf_token")):
        raise HTTPException(status_code=403)
