"""Application entry point: factory, logging setup and public routes."""

import logging
import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import get_settings
from app.web.routes import admin, auth, design, test_cases

# Resolved from __file__ so the server works from any working directory.
STATIC_DIR = Path(__file__).resolve().parent / "static"

logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    app = FastAPI(title="Test Case Manager")
    settings = get_settings()
    # Signed, HTTP-only session cookie. The session holds user_id and the CSRF
    # token and nothing else: everything else is read from the DB per request.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.SECRET_KEY,
        https_only=(settings.ENV != "dev"),
        same_site="lax",
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(design.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(test_cases.router)
    logging.getLogger(__name__).info("starting app (env=%s)", settings.ENV)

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
