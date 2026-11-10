"""Application entry point: factory, logging setup and public routes."""

import logging
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler as default_http_exception_handler
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import Message, Receive, Scope, Send

from app.core.config import get_settings
from app.web.routes import admin, auth, design, folders, test_cases
from app.web.templates import render

# Resolved from __file__ so the server works from any working directory.
STATIC_DIR = Path(__file__).resolve().parent / "static"

# spec.md §8: 14 days. Passed explicitly so the number is a decision, not an
# inheritance of Starlette's default.
SESSION_MAX_AGE_SECONDS = 14 * 24 * 60 * 60

log = logging.getLogger(__name__)

logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


class SecurityHeadersMiddleware:
    """The three baseline security headers, on every HTTP response (9a §6).

    HSTS is deliberately absent: it belongs with TLS termination (9b), and
    setting it before HTTPS exists can lock a browser out of the http:// site.
    """

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message["headers"])
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"x-frame-options", b"DENY"))
                headers.append((b"referrer-policy", b"same-origin"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    app = FastAPI(title="Test Case Manager")
    settings = get_settings()
    # Signed, HTTP-only session cookie. The session holds user_id and the CSRF
    # token and nothing else: everything else is read from the DB per request.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.SECRET_KEY,
        https_only=settings.SECURE_COOKIES,
        same_site="lax",
        max_age=SESSION_MAX_AGE_SECONDS,
    )
    app.add_middleware(SecurityHeadersMiddleware)

    async def http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        # 404 and 403 get the styled page (9a §4); every other HTTP exception
        # — e.g. the 303 redirect require_login raises — keeps FastAPI's
        # default handling.
        template = {403: "errors/403.html", 404: "errors/404.html"}.get(exc.status_code)
        if template is None:
            return await default_http_exception_handler(request, exc)
        # The handler runs outside dependency injection, so current_user is
        # not resolved: the page must render for an anonymous visitor too,
        # and a 500 handler that raises turns one error into two.
        return render(request, template, status_code=exc.status_code)

    async def unhandled_exception(request: Request, exc: Exception) -> HTMLResponse:
        # The full traceback goes to the server log; the page shows a
        # sentence and a way back — never the exception or the request data.
        # A stack trace in a browser is how internal paths, library versions
        # and occasionally credentials escape (9a §4).
        log.exception("unhandled exception on %s %s", request.method, request.url.path)
        return render(request, "errors/500.html", status_code=500)

    app.add_exception_handler(StarletteHTTPException, http_exception)
    app.add_exception_handler(Exception, unhandled_exception)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(design.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(folders.router)
    app.include_router(test_cases.router)
    # Log the setting whose misconfiguration is otherwise silent.
    logging.getLogger(__name__).info(
        "starting app (secure_cookies=%s)", settings.SECURE_COOKIES
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


try:
    app = create_app()
except ValidationError as exc:
    # Die with one actionable line instead of a traceback deep in pydantic.
    missing = [".".join(str(part) for part in error["loc"]) for error in exc.errors()]
    raise SystemExit(
        f"Configuration error: {', '.join(missing)}. "
        "Copy .env.example to .env and set SECRET_KEY. "
        'Generate a key with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
    ) from None
