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


def render(
    request: Request,
    template: str,
    context: dict[str, object] | None = None,
    user: User | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Render a template with the per-request values every page needs.

    current_user and csrf_token are merged in here rather than passed by each
    route: a forgotten token renders a logout form that 403s, and no test of
    the forgetting route would notice. render's own values win, so a context
    cannot shadow them.
    """
    merged = {
        **(context or {}),
        "current_user": user,
        "csrf_token": _session_token(request),
    }
    return templates.TemplateResponse(request, template, merged, status_code=status_code)
