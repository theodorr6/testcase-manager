"""Authentication routes (spec.md §7, §8)."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.security import generate_csrf_token
from app.db.session import get_db
from app.models.user import User
from app.services.users import authenticate
from app.web.deps import get_current_user, require_csrf, require_login
from app.web.templates import templates

router = APIRouter()

# One message for wrong password, unknown email and deactivated account alike:
# revealing which addresses are registered is a leak (spec.md §8).
LOGIN_ERROR = "Invalid email or password."


def _session_token(request: Request) -> str:
    """The session's CSRF token, issuing one if the session holds none yet."""
    token = request.session.get("csrf_token")
    if token is None:
        token = generate_csrf_token()
        request.session["csrf_token"] = token
    return token


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user),
) -> Response:
    if user is not None:
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request,
        "login.html",
        {"csrf_token": _session_token(request), "current_user": None},
    )


@router.post("/login")
async def login_submit(
    request: Request,
    db: Session = Depends(get_db),
    _csrf: None = Depends(require_csrf),
) -> Response:
    form = await request.form()
    user = authenticate(db, str(form.get("email", "")), str(form.get("password", "")))
    if user is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"csrf_token": _session_token(request), "current_user": None, "error": LOGIN_ERROR},
            status_code=400,
        )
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
    # /test-cases 404s until iteration 4; that is expected.
    return RedirectResponse(url="/test-cases", status_code=303)
