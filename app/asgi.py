"""ASGI entry point for Vercel and uvicorn: `app.asgi:app`.

If the app cannot start (missing environment variable, database unreachable), a
small fallback app answers every request with a setup page naming the problem,
instead of the platform's generic 500 page. Secret values are never shown.
"""

from __future__ import annotations

import html
import logging

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from app.main import ConfigurationError, create_app

logger = logging.getLogger("app.startup")

ENV_NAMES = {
    "secret_key": "SANTA_SECRET_KEY",
    "database_url": "DATABASE_URL",
    "brevo_api_key": "BREVO_API_KEY",
    "email_from_address": "SANTA_EMAIL_FROM_ADDRESS",
}


def _describe(exc: Exception) -> list[str]:
    if isinstance(exc, ValidationError):
        problems = []
        for err in exc.errors():
            if not err["loc"]:  # whole-settings check: message is written for the organiser
                problems.append(str(err["msg"]).removeprefix("Value error, ").rstrip(".") + ".")
                continue
            field = str(err["loc"][0])
            name = ENV_NAMES.get(field, f"SANTA_{field.upper()}")
            if err["type"] == "missing":
                problems.append(f"{name} is not set.")
            else:
                problems.append(f"{name} is invalid: {err['msg']}.")
        return problems
    if isinstance(exc, ConfigurationError):
        return [str(exc)]
    return [f"Startup failed: {type(exc).__name__}. Check the function logs for details."]


def _setup_error_app(problems: list[str]) -> FastAPI:
    fallback = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    items = "".join(f"<li>{html.escape(p)}</li>" for p in problems)
    page = (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'><title>Setup incomplete</title>"
        "<body style='font-family:system-ui,sans-serif;background:#163024;color:#1c2a22;margin:0;padding:40px 16px'>"
        "<main style='max-width:560px;margin:auto;background:#fffdf8;border-radius:14px;padding:32px;border-top:4px solid #9e2a2b'>"
        "<h1 style='margin-top:0;color:#1f3d2b'>Secret Santa is not set up yet</h1>"
        f"<p>The organiser needs to fix the following in Vercel project settings:</p><ul>{items}</ul>"
        "<p style='color:#5d6b62;font-size:14px'>After changing environment variables, redeploy the project.</p>"
        "</main></body></html>"
    )

    @fallback.api_route("/{path:path}", methods=["GET", "POST", "HEAD"])
    def _setup_page(request: Request, path: str) -> HTMLResponse:
        return HTMLResponse(page, status_code=503)

    return fallback


try:
    app = create_app()
except Exception as exc:  # noqa: BLE001 - any startup failure gets the setup page
    logging.basicConfig(level=logging.INFO)
    logger.exception("Startup failed")
    app = _setup_error_app(_describe(exc))
