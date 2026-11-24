"""Shared Jinja2 template instance.

Route modules import `templates` rather than building their own, so the
template directory is resolved exactly once — from `__file__`, never from the
working directory (the same bug iteration 1b fixed in conftest.py).
"""

from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.core.security import generate_csrf_token
from app.models.user import User

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))


def _human_size(num_bytes: int) -> str:
    """1234 → "1.2 KB": byte counts in human units for the detail page's
    Files column (20a, section 8). A filter because templates may format
    but not compute (spec.md §10)."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB"):
        if size < 1024 or unit == "MB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


# Filters registered on the shared environment, so every template sees them.
templates.env.filters["human_size"] = _human_size


def _session_token(request: Request) -> str:
    """The session's CSRF token, issuing one if the session holds none yet."""
    token = request.session.get("csrf_token")
    if token is None:
        token = generate_csrf_token()
        request.session["csrf_token"] = token
    return token


# The cookie's whole value space (spec.md §9). Anything else is absent, not an error.
THEME_VALUES = ("light", "dark")


def _resolved_theme(request: Request) -> str | None:
    """The theme cookie's value, or None when it is absent or invalid.

    The cookie is deliberately unsigned (DECISIONS.md 2026-11-24): the theme
    is a device preference and the worst a forged value does is show the
    wrong colours, so a tampered or stale value is treated as absent —
    follow the OS — rather than an error.
    """
    value = request.cookies.get("theme")
    return value if value in THEME_VALUES else None


def set_flash(
    request: Request, text: str, href: str | None = None, label: str | None = None
) -> None:
    """Store the one toast message for the next full page render (spec.md §9).

    The session is a signed cookie, so the payload is three short strings and
    nothing user-supplied: the text is generated ("TC-42 created"), and the
    case's NAME stays out — it is long, and user content in a cookie buys
    nothing.
    """
    request.session["flash"] = {"text": text, "href": href, "label": label}


def render(
    request: Request,
    template: str,
    context: dict[str, object] | None = None,
    user: User | None = None,
    status_code: int = 200,
    page: bool = True,
) -> HTMLResponse:
    """Render a template with the per-request values every page needs.

    current_user and csrf_token are merged in here rather than passed by each
    route: a forgotten token renders a logout form that 403s, and no test of
    the forgetting route would notice. render's own values win, so a context
    cannot shadow them.

    page=False marks a fragment call site (a dialog's contents, a re-rendered
    form partial). The flash is popped only on a full page: a fragment that
    popped it would eat the message — it is swapped into a dialog that is
    about to be replaced by the reload, and the user would see nothing
    (spec.md §9, the iteration 22 part that goes wrong).
    """
    merged = {
        **(context or {}),
        "current_user": user,
        "csrf_token": _session_token(request),
        "theme": _resolved_theme(request),
        "flash": request.session.pop("flash", None) if page else None,
    }
    return templates.TemplateResponse(request, template, merged, status_code=status_code)
