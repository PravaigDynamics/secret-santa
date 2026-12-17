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
    SESSION_PENDING_KEY,
    current_email,
    flash,
    get_db,
    get_sender,
    get_settings_dep,
    is_admin,
    optional_participant,
    render,
)
from app.emailer import EmailSender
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


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)) -> Response:
    if current_email(request):
        return _redirect("/draw")
    return render(request, "login.html", event=services.get_event(db))


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    sender: EmailSender = Depends(get_sender),
) -> Response:
    verify_csrf(request, csrf)
    try:
        normalised = services.request_login_code(db, settings, sender, email)
    except services.ServiceError as exc:
        return render(request, "login.html", status_code=400, event=services.get_event(db), error=str(exc), email=email)
    request.session[SESSION_PENDING_KEY] = normalised
    return _redirect("/verify")


@router.get("/verify")
def verify_page(request: Request) -> Response:
    pending = request.session.get(SESSION_PENDING_KEY)
    if not pending:
        return _redirect("/login")
    return render(request, "verify.html", email=pending)


@router.post("/verify")
def verify_submit(
    request: Request,
    code: str = Form(...),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    pending = request.session.get(SESSION_PENDING_KEY)
    if not pending:
        return _redirect("/login")
    try:
        email = services.verify_login_code(db, settings, pending, code)
    except services.ServiceError as exc:
        return render(request, "verify.html", status_code=400, email=pending, error=str(exc))
    request.session.pop(SESSION_PENDING_KEY, None)
    request.session[SESSION_EMAIL_KEY] = email
    if services.find_participant(db, email) is None and email in settings.admin_email_set:
        return _redirect("/admin")
    return _redirect("/draw")


@router.post("/verify/resend")
def resend_code(
    request: Request,
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    sender: EmailSender = Depends(get_sender),
) -> Response:
    verify_csrf(request, csrf)
    pending = request.session.get(SESSION_PENDING_KEY)
    if not pending:
        return _redirect("/login")
    try:
        services.request_login_code(db, settings, sender, pending)
        flash(request, "A new code is on its way.", "success")
    except services.ServiceError as exc:
        flash(request, str(exc), "error")
    return _redirect("/verify")


@router.post("/logout")
def logout(request: Request, csrf: str = Form("")) -> Response:
    verify_csrf(request, csrf)
    request.session.clear()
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
        request.session.clear()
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
