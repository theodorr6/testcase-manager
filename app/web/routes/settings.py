"""The signed-in user's own settings (spec.md §7, §8, iteration 25b).

The page shows the username, read-only, and a form to change your own
password. Changing it is NOT the admin's reset: an admin overriding someone
else's password is not proving identity, this form is proving it (spec.md
§8) — so the current password is required, checked with verify_password,
and only then does the same set_password path the admin form uses write
the new hash. There is no second implementation of password handling.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.security import verify_password
from app.db.session import get_db
from app.models.user import User
from app.services import users as users_service
from app.web.deps import require_csrf, require_login
from app.web.forms import PasswordForm, field_errors
from app.web.templates import render, set_flash

router = APIRouter()


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    user: User = Depends(require_login),
) -> HTMLResponse:
    return render(request, "settings.html", {"errors": {}}, user=user)


@router.post("/settings/password")
async def change_own_password(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    # Identity proof, checked before anything is set (spec.md §8): someone
    # who sat down at an unlocked laptop can reach this form, not the
    # account holder. One field-level message — which part of the password
    # was wrong is not said.
    if not verify_password(user.password_hash, str(form.get("current_password", ""))):
        return render(
            request,
            "settings.html",
            {"errors": {"current_password": "Current password is incorrect."}},
            user=user,
            status_code=400,
        )
    try:
        data = PasswordForm(
            password=str(form.get("password", "")),
            password_confirm=str(form.get("password_confirm", "")),
        )
    except ValidationError as exc:
        return render(
            request,
            "settings.html",
            {"errors": field_errors(exc)},
            user=user,
            status_code=400,
        )
    users_service.set_password(db, user, password=data.password)
    set_flash(request, "Password changed")
    # The session survives on purpose: it holds a user id and nothing
    # derived from the password, so it keeps verifying. spec.md §8 records
    # that this signs out no device and why — there is no server-side
    # session store to revoke.
    return RedirectResponse(url="/settings", status_code=303)
