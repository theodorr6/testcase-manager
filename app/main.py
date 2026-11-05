"""Application entry point: factory, logging setup and public routes."""

import logging
import sys

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.core.config import get_settings

logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    app = FastAPI(title="Test Case Manager")
    try:
        settings = get_settings()
    except ValidationError as exc:
        missing = [".".join(str(part) for part in error["loc"]) for error in exc.errors()]
        raise SystemExit(
            f"Configuration error: {', '.join(missing)}. "
            "Copy .env.example to .env and set SECRET_KEY. "
            'Generate a key with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        ) from None
    logging.getLogger(__name__).info("starting app (env=%s)", settings.ENV)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return app


app = create_app()
