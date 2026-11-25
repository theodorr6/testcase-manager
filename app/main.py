"""Application entry point: factory, logging setup and public routes."""

import logging
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler as default_http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import Message, Receive, Scope, Send

from app.api import routes as api_routes
from app.core.config import get_settings
from app.services import attachments as attachments_service

# settings_routes: the bare name would shadow create_app's `settings =
# get_settings()` local the moment that line runs (iteration 25b).
from app.web.routes import admin, auth, design, folders, test_cases
from app.web.routes import settings as settings_routes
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


# The POSTs that carry file uploads as multipart: the web create and update
# (20a/20b) and the API attachment route (21b). The API's JSON
# POST /api/test-cases matches too, and that is harmless: the ceiling is
# 10 files × 10 MB plus envelope headroom, far above any legitimate body,
# and a genuinely huge one deserves the 413 regardless of content type.
_UPLOAD_POST_PATHS = re.compile(r"^/(?:api/)?test-cases(?:/\d+)?(?:/attachments)?$")


class UploadSizeMiddleware:
    """413 for upload bodies over the ceiling, before anything reads them.

    This must be MIDDLEWARE, not a check in the handler and not a dependency:
    POST /test-cases takes Depends(require_csrf), which calls
    `await request.form()`; dependencies resolve before the handler runs, so
    by the time handler code executes Starlette has already parsed and
    spooled the whole multipart body. A two-gigabyte POST would be read in
    full before anything rejected it. Dependency ordering could be made to
    work and would break the first time someone reorders a signature;
    middleware runs before all of it, for every route (20a, section 4).

    A chunked request carries no Content-Length, so the ceiling cannot apply
    to it: the route enforces a cumulative byte cap while streaming and
    aborts when it is passed — the per-file cap alone does not bound ten
    files (20a, section 4).
    """

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        if not _UPLOAD_POST_PATHS.match(scope["path"]):
            await self.app(scope, receive, send)
            return
        length = _content_length(scope)
        if length is not None and length > attachments_service.UPLOAD_BODY_CEILING:
            # The body is deliberately never read: that is the point of
            # doing this before the form is parsed. An /api/* failure
            # answers JSON (spec.md §8, 21a §5) — and this middleware runs
            # outside the exception handlers, so it chooses the shape itself.
            detail = "The uploaded files are too large (10 files, 10 MB each)."
            if scope["path"].startswith("/api/"):
                await JSONResponse(status_code=413, content={"detail": detail})(
                    scope, receive, send
                )
            else:
                await Response(status_code=413, content=detail, media_type="text/plain")(
                    scope, receive, send
                )
            return
        await self.app(scope, receive, send)


def _content_length(scope: Scope) -> int | None:
    """The Content-Length header as an int, or None when absent or broken."""
    for name, value in scope["headers"]:
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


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
    # Last added, outermost: it must run before the session, before the
    # router, and before any dependency could parse the body.
    app.add_middleware(UploadSizeMiddleware)

    async def http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        # spec.md §8: an /api/* failure answers JSON, never the styled page —
        # a client parsing JSON that gets markup cannot say what went wrong
        # (21a §5). Web routes are untouched below.
        if request.url.path.startswith("/api/"):
            # exc.headers carried through: the 401s from require_api_token
            # set WWW-Authenticate (RFC 7235), and a JSON body must not drop
            # it (21b — 21a's handler predated any route that raises with
            # headers of its own).
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )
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
        # Same JSON rule as the HTTP-exception handler: a /api/* failure is
        # never the styled 500 page (21a §5).
        if request.url.path.startswith("/api/"):
            return JSONResponse(status_code=500, content={"detail": "Internal server error."})
        return render(request, "errors/500.html", status_code=500)

    app.add_exception_handler(StarletteHTTPException, http_exception)
    app.add_exception_handler(Exception, unhandled_exception)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(design.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(folders.router)
    app.include_router(settings_routes.router)
    app.include_router(test_cases.router)
    # Deliberately no /v1 segment: the only client lives in this repo and is
    # versioned with the API (DECISIONS.md 2026-11-21), so a version prefix
    # would be ceremony for a compatibility problem that cannot arise
    # (21b §2). Not an oversight.
    app.include_router(api_routes.router, prefix="/api")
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
