"""Shared FastAPI dependencies and rendering helpers."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Participant
from app.security import csrf_token
from app.services import find_participant, session_is_valid

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SESSION_EMAIL_KEY = "email"
SESSION_TOKENS_KEY = "devices"  # {email: device token}; survives sign-out so the device can sign back in
FLASH_KEY = "flash"


class LoginRequired(Exception):
    """Raised by dependencies when no one is signed in; handled by redirecting to /login."""


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    yield from request.app.state.database.session()


def current_email(request: Request) -> str | None:
    return request.session.get(SESSION_EMAIL_KEY)


def device_tokens(request: Request) -> dict[str, str]:
    tokens = request.session.get(SESSION_TOKENS_KEY)
    return dict(tokens) if isinstance(tokens, dict) else {}


def remember_device(request: Request, email: str, token: str) -> None:
    tokens = device_tokens(request)
    tokens[email] = token
    request.session[SESSION_TOKENS_KEY] = tokens
    request.session[SESSION_EMAIL_KEY] = email


def is_admin(request: Request) -> bool:
    email = current_email(request)
    return bool(email) and email in request.app.state.settings.admin_email_set


def require_login(request: Request, db: Session = Depends(get_db)) -> str:
    email = current_email(request)
    if not email:
        raise LoginRequired
    if not session_is_valid(db, request.app.state.settings, email, device_tokens(request).get(email)):
        # The organiser reset this sign-in, or the session belongs to an old device.
        request.session.pop(SESSION_EMAIL_KEY, None)
        flash(request, "You were signed out. Please sign in again.", "info")
        raise LoginRequired
    return email


def require_admin(request: Request, email: str = Depends(require_login)) -> str:
    if email not in request.app.state.settings.admin_email_set:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the organiser can open this page.")
    return email


def optional_participant(
    email: str = Depends(require_login), db: Session = Depends(get_db)
) -> Participant | None:
    return find_participant(db, email)


def flash(request: Request, text: str, kind: str = "info") -> None:
    messages: list[dict[str, str]] = request.session.get(FLASH_KEY, [])
    messages.append({"kind": kind, "text": text})
    request.session[FLASH_KEY] = messages


def render(request: Request, template: str, status_code: int = 200, **context: Any):  # type: ignore[no-untyped-def]
    settings: Settings = request.app.state.settings
    base = {
        "request": request,
        "app_name": settings.app_name,
        "csrf_token": csrf_token(request),
        "flashes": request.session.pop(FLASH_KEY, []),
        "user_email": current_email(request),
        "is_admin": is_admin(request),
        "domain_suffix": settings.domain_suffix,
    }
    base.update(context)
    return TEMPLATES.TemplateResponse(request, template, base, status_code=status_code)
