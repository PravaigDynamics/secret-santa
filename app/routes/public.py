"""Participant-facing routes: sign in, sign out and the draw."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app import services
from app.config import Settings
from app.deps import (
    SESSION_EMAIL_KEY,
    current_email,
    device_tokens,
    flash,
    get_db,
    get_settings_dep,
    is_admin,
    optional_participant,
    remember_device,
    render,
)
from app.models import Participant
from app.security import verify_csrf

logger = logging.getLogger(__name__)
router = APIRouter()


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


@router.get("/")
def home(request: Request) -> Response:
    return _redirect("/draw" if current_email(request) else "/login")


@router.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _login_page(request: Request, db: Session, status_code: int = 200, **ctx):  # type: ignore[no-untyped-def]
    return render(
        request,
        "login.html",
        status_code=status_code,
        event=services.get_event(db),
        passcode_open=bool(services.get_passcode(db)),
        **ctx,
    )


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)) -> Response:
    if current_email(request):
        return _redirect("/draw")
    return _login_page(request, db)


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(""),
    passcode: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    try:
        normalised, token = services.sign_in_with_passcode(db, settings, email, passcode, device_tokens(request))
    except services.ServiceError as exc:
        return _login_page(request, db, status_code=400, error=str(exc), email=email)
    remember_device(request, normalised, token)
    if normalised in settings.admin_email_set and services.find_participant(db, normalised) is None:
        return _redirect("/admin")
    return _redirect("/draw")


@router.get("/verify", include_in_schema=False)
def old_verify_link() -> Response:
    return _redirect("/login")


@router.post("/logout")
def logout(request: Request, csrf: str = Form("")) -> Response:
    verify_csrf(request, csrf)
    # Keep the device token so this device can sign back in later.
    request.session.pop(SESSION_EMAIL_KEY, None)
    return _redirect("/login")


@router.get("/draw")
def draw_page(
    request: Request,
    participant: Participant | None = Depends(optional_participant),
    db: Session = Depends(get_db),
) -> Response:
    event = services.get_event(db)
    if participant is None:
        if is_admin(request):
            return _redirect("/admin")
        request.session.pop(SESSION_EMAIL_KEY, None)
        return _redirect("/login")
    receiver = services.assignment_for(db, participant)
    return render(request, "draw.html", event=event, participant=participant, receiver=receiver)


@router.post("/draw")
def draw_submit(
    request: Request,
    csrf: str = Form(""),
    participant: Participant | None = Depends(optional_participant),
    db: Session = Depends(get_db),
) -> Response:
    verify_csrf(request, csrf)
    wants_json = request.headers.get("x-requested-with") == "fetch"
    if participant is None:
        if wants_json:
            return JSONResponse({"error": "You are not on the Secret Santa list."}, status_code=403)
        return _redirect("/login")
    try:
        receiver = services.reveal(db, participant)
    except services.ServiceError as exc:
        if wants_json:
            return JSONResponse({"error": str(exc)}, status_code=409)
        flash(request, str(exc), "error")
        return _redirect("/draw")
    if wants_json:
        return JSONResponse({"receiver": receiver.name})
    return _redirect("/draw")
