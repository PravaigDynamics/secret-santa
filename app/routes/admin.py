"""Organiser routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app import services
from app.config import Settings
from app.deps import device_tokens, flash, get_db, get_settings_dep, remember_device, render, require_admin
from app.security import verify_csrf

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def _back() -> RedirectResponse:
    return RedirectResponse("/admin", status_code=303)


@router.get("")
def dashboard(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)
) -> Response:
    return render(
        request,
        "admin/dashboard.html",
        share_url=settings.public_url or str(request.base_url).rstrip("/"),
        passcode=services.get_passcode(db),
        organiser_pin_set=services.organiser_pin_is_set(db),
        signed_in=services.signed_in_emails(db),
        organisers=sorted(settings.admin_email_set),
        event=services.get_event(db),
        participants=services.list_participants(db),
        exclusions=services.list_exclusions(db),
        status=services.draw_status(db),
    )


@router.post("/event")
def save_event(
    request: Request,
    title: str = Form(""),
    budget: str = Form(""),
    exchange_date: str = Form(""),
    note: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
) -> Response:
    verify_csrf(request, csrf)
    services.update_event(db, title=title, budget=budget, exchange_date=exchange_date, note=note)
    flash(request, "Event details saved.", "success")
    return _back()


@router.post("/passcode")
def save_passcode(
    request: Request,
    passcode: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    value = services.set_passcode(db, passcode, settings)
    flash(request, "Passcode saved." if value else "Passcode cleared. Only organisers can sign in now.", "success")
    return _back()


@router.post("/organiser-pin")
def save_organiser_pin(
    request: Request,
    pin: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    me: str = Depends(require_admin),
) -> Response:
    verify_csrf(request, csrf)
    services.set_organiser_pin(db, settings, pin)
    # Changing the PIN signs out older PIN sessions; keep the person who changed it signed in.
    if device_tokens(request).get(me, "").startswith(services.ORGANISER_TOKEN_PREFIX):
        remember_device(request, me, services.organiser_session_token(db))
    flash(request, "Organiser PIN saved. Both organisers can now sign in on any device with their email and this PIN.", "success")
    return _back()


@router.post("/devices/reset")
def reset_device(
    request: Request,
    email: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    me: str = Depends(require_admin),
) -> Response:
    verify_csrf(request, csrf)
    if email.strip().lower() == me:
        flash(request, "You cannot reset your own sign-in while using it. Ask the other organiser.", "error")
        return _back()
    services.reset_device(db, email)
    flash(request, f"{email} can now sign in again on a new device.", "success")
    return _back()


@router.post("/participants")
def import_participants(
    request: Request,
    entries: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    result = services.add_participants(db, settings, entries)
    if result.added:
        flash(request, f"Added {len(result.added)} people.", "success")
    for line in result.skipped[:10]:
        flash(request, f"Skipped {line}", "error")
    if len(result.skipped) > 10:
        flash(request, f"...and {len(result.skipped) - 10} more lines skipped.", "error")
    if not result.added and not result.skipped:
        flash(request, "Nothing to add. Paste one person per line.", "error")
    return _back()


@router.post("/late-joiners")
def add_late_joiners(
    request: Request,
    entries: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    result = services.add_late_joiners(db, settings, entries)
    if result.added:
        flash(request, f"Added {', '.join(result.added)} to the draw. Nobody who has already drawn was affected.", "success")
    for line in result.skipped[:10]:
        flash(request, f"Skipped {line}", "error")
    if not result.added and not result.skipped:
        flash(request, "Nothing to add. Paste one person per line.", "error")
    return _back()


@router.post("/participants/{participant_id}/rename")
def rename_participant(
    request: Request, participant_id: int, name: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)
) -> Response:
    verify_csrf(request, csrf)
    new_name = services.rename_participant(db, participant_id, name)
    flash(request, f"Renamed to {new_name}. Their pair is unchanged.", "success")
    return _back()


@router.post("/participants/{participant_id}/delete")
def remove_participant(
    request: Request, participant_id: int, csrf: str = Form(""), db: Session = Depends(get_db)
) -> Response:
    verify_csrf(request, csrf)
    services.delete_participant(db, participant_id)
    flash(request, "Participant removed.", "success")
    return _back()


@router.post("/exclusions")
def create_exclusion(
    request: Request,
    person_a: int = Form(...),
    person_b: int = Form(...),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
) -> Response:
    verify_csrf(request, csrf)
    services.add_exclusion(db, person_a, person_b)
    flash(request, "Exclusion added.", "success")
    return _back()


@router.post("/exclusions/{exclusion_id}/delete")
def remove_exclusion(
    request: Request, exclusion_id: int, csrf: str = Form(""), db: Session = Depends(get_db)
) -> Response:
    verify_csrf(request, csrf)
    services.delete_exclusion(db, exclusion_id)
    flash(request, "Exclusion removed.", "success")
    return _back()


@router.post("/lock")
def lock(request: Request, csrf: str = Form(""), db: Session = Depends(get_db)) -> Response:
    verify_csrf(request, csrf)
    count = services.lock_and_generate(db)
    flash(request, f"Draw locked. {count} pairs generated. Share the link now.", "success")
    return _back()


@router.post("/reset")
def reset(
    request: Request, confirm: str = Form(""), csrf: str = Form(""), db: Session = Depends(get_db)
) -> Response:
    verify_csrf(request, csrf)
    services.reset_draw(db, force=confirm.strip().upper() == "RESET")
    flash(request, "Draw reset. You can edit the list and lock again.", "success")
    return _back()


@router.post("/wipe")
def wipe(
    request: Request,
    confirm: str = Form(""),
    csrf: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Response:
    verify_csrf(request, csrf)
    if confirm.strip().upper() != "WIPE":
        flash(request, "Type WIPE to confirm deleting everything.", "error")
        return _back()
    services.wipe_everything(db, keep_signed_in=settings.admin_email_set)
    flash(request, "All participants, exclusions and pairs were deleted.", "success")
    return _back()
