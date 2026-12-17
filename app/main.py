"""Application factory."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings, get_settings
from app.db import Database
from app.deps import LoginRequired, flash, render
from app.emailer import ConsoleEmailSender, EmailSender, build_sender
from app.logging_config import configure_logging
from app.routes import admin, public
from app.services import ServiceError

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
_FALLBACK_ERROR_HTML = (
    "<!doctype html><html lang=en><meta charset=utf-8><title>Something went wrong</title>"
    "<link rel=stylesheet href=/static/css/style.css><body class=page><main class=shell><section class=card>"
    "<h1>Something went wrong</h1><p class=muted>Please try again in a moment. If it keeps happening, "
    "tell the organiser.</p><a class='btn btn-primary' href=/>Back to start</a></section></main></body></html>"
)


class ConfigurationError(RuntimeError):
    """Startup problem with a message safe to show the organiser."""


def create_app(settings: Settings | None = None, email_sender: EmailSender | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    if os.environ.get("VERCEL") and settings.is_sqlite:
        raise ConfigurationError(
            "DATABASE_URL is not set. In Vercel open Storage, create a Neon Postgres database and connect it to this project."
        )
    try:
        sender = email_sender or build_sender(settings)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
    if os.environ.get("VERCEL") and isinstance(sender, ConsoleEmailSender):
        raise ConfigurationError("BREVO_API_KEY is not set. Add it under Settings, Environment Variables, otherwise nobody receives a sign-in code.")

    database = Database(settings.database_url)
    try:
        database.create_all()
    except Exception as exc:
        logger.exception("Database setup failed")
        raise ConfigurationError(
            "Could not connect to the database. Check that the Neon database is connected to this project."
        ) from exc

    app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.database = database
    app.state.email_sender = sender

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="santa_session",
        max_age=settings.session_max_age_hours * 3600,
        same_site="lax",
        https_only=settings.session_https_only,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(public.router)
    app.include_router(admin.router)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, _exc: LoginRequired) -> Response:
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> Response:
        flash(request, str(exc), "error")
        target = "/admin" if request.url.path.startswith("/admin") else "/draw"
        return RedirectResponse(target, status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> Response:
        return render(request, "message.html", status_code=exc.status_code, title="Something went wrong", message=exc.detail)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> Response:
        # Runs outside the session middleware, so it cannot use the normal template context.
        logger.exception("Unhandled error", extra={"path": request.url.path})
        return HTMLResponse(_FALLBACK_ERROR_HTML, status_code=500)

    logger.info("App started", extra={"email_backend": settings.email_backend, "admins": len(settings.admin_email_set)})
    return app
