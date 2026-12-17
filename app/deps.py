"""Shared FastAPI dependencies and rendering helpers."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import Settings
from app.emailer import EmailSender
from app.models import Participant
from app.security import csrf_token
from app.services import find_participant

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SESSION_EMAIL_KEY = "email"
SESSION_PENDING_KEY = "pending_email"
FLASH_KEY = "flash"


class LoginRequired(Exception):
    """Raised by dependencies when no one is signed in; handled by redirecting to /login."""


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_sender(request: Request) -> EmailSender:
    return request.app.state.email_sender


def get_db(request: Request) -> Iterator[Session]:
    yield from request.app.state.database.session()


def current_email(request: Request) -> str | None:
    return request.session.get(SESSION_EMAIL_KEY)


def is_admin(request: Request) -> bool:
    email = current_email(request)
    return bool(email) and email in request.app.state.settings.admin_email_set


def require_login(request: Request) -> str:
    email = current_email(request)
    if not email:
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
