"""Authentication routes (spec.md §7, §8)."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.security import generate_csrf_token
from app.db.session import get_db
from app.models.user import User
from app.services.users import authenticate
from app.web.deps import get_current_user, require_csrf, require_login
from app.web.templates import render

router = APIRouter()

# One message for wrong password, unknown username and deactivated account alike:
# revealing which usernames are registered is a leak (spec.md §8).
LOGIN_ERROR = "Invalid username or password."


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    user: User | None = Depends(get_current_user),
) -> Response:
    if user is not None:
        return RedirectResponse(url="/", status_code=303)
    return render(request, "login.html")


@router.post("/login")
async def login_submit(
    request: Request,
    db: Session = Depends(get_db),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    user = authenticate(db, str(form.get("username", "")), str(form.get("password", "")))
    if user is None:
        return render(request, "login.html", {"error": LOGIN_ERROR}, status_code=400)
    # Clear before re-populating: a session id planted before login (session
    # fixation) dies with its data, and the CSRF token rotates with it.
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = generate_csrf_token()
    return RedirectResponse(url="/", status_code=303)


@router.post("/logout")
async def logout(
    request: Request,
    _user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> Response:
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


@router.get("/")
def root(user: User = Depends(require_login)) -> Response:
    return RedirectResponse(url="/test-cases", status_code=303)
