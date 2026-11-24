"""Authentication routes (spec.md §7, §8)."""

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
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


# A year: the theme is a device preference, not a session fact (spec.md §9),
# so it outlives any session and expires on its own when the device is
# forgotten. A short age would re-ask people to choose every few weeks.
THEME_COOKIE_MAX_AGE = 365 * 24 * 60 * 60


@router.post("/theme")
async def theme_toggle(
    request: Request,
    _user: User = Depends(require_login),
    _csrf: None = Depends(require_csrf),
) -> RedirectResponse:
    """Flip the theme cookie and return to the page that asked for it.

    POST only: a GET must not change it, or a prefetch or a crawler would
    flip people's themes (23a, section 3).
    """
    form = await request.form()
    # The server cannot read the operating system's preference — no header
    # carries it, and the toggle is a form, not a script — so the cookie is
    # the only state it knows: force dark unless it already forces dark,
    # in which case force light. _resolved_theme makes the same call about
    # a junk value: to the toggle it is absent too.
    value = "light" if request.cookies.get("theme") == "dark" else "dark"
    next_path = str(form.get("next") or "")
    # A valid redirect target is a path: it starts with / but the second
    # character may be neither / nor \\. Both make a protocol-relative URL —
    # //evil.example obviously, and /\evil.example too, because browsers
    # normalise backslashes to forward slashes in URLs: the check that only
    # rejects // is the classic bypass, and the backslash half is the part
    # nobody remembers. Control characters are refused as well: a newline in
    # the Location header can be split into a second, attacker-chosen header
    # by a lenient consumer. Anything that fails the check goes to the list.
    if (
        not next_path.startswith("/")
        or len(next_path) > 1
        and next_path[1] in "/\\"
        or any(ord(c) < 32 or ord(c) == 127 for c in next_path)
    ):
        next_path = "/test-cases"
    response = RedirectResponse(url=next_path, status_code=303)
    response.set_cookie(
        "theme",
        value,
        max_age=THEME_COOKIE_MAX_AGE,
        samesite="lax",
        httponly=True,
        # Read per request, not at startup: hardcoding True would silently
        # break the toggle on an http:// laptop — the trap SECURE_COOKIES
        # is the session cookie's answer to (README.md → TLS).
        secure=get_settings().SECURE_COOKIES,
    )
    return response


@router.get("/")
def root(user: User = Depends(require_login)) -> Response:
    return RedirectResponse(url="/test-cases", status_code=303)
