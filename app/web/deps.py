"""FastAPI dependencies: current user, login/admin gates and CSRF (spec.md §3, §8)."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.security import tokens_match
from app.db.session import get_db
from app.models.user import User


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


async def require_csrf(request: Request) -> None:
    """Every state-changing form must carry the session's CSRF token (§8)."""
    form = await request.form()
    if not tokens_match(request.session.get("csrf_token"), form.get("csrf_token")):
        raise HTTPException(status_code=403)
