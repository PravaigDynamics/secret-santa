"""Business logic: login codes, participants, exclusions and the draw.

Every organiser change first takes a row lock on the single Event row, so two
organiser actions (or an edit racing "Lock and generate") are applied one after
the other on Postgres. SQLite serialises writers on its own.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.draw import DrawError, generate_pairs
from app.emailer import EmailDeliveryError, EmailSender, OutgoingEmail
from app.models import Assignment, Event, Exclusion, LoginCode, Participant, utcnow
from app.security import codes_match, generate_code, hash_code

logger = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
DEFAULT_TITLE = "Pravaig Secret Santa"
MAX_PARTICIPANTS = 500
FAILED_LOGINS_PER_HOUR = 15


class ServiceError(Exception):
    """A user-facing error with a safe message."""


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalise_email(raw: str) -> str:
    return raw.strip().lower()


# --------------------------------------------------------------------------- event


def get_event(db: Session) -> Event:
    event = db.get(Event, 1)
    if event is None:
        try:
            db.add(Event(id=1, title=DEFAULT_TITLE))
            db.commit()
        except IntegrityError:  # another request created it first
            db.rollback()
        event = db.get(Event, 1)
        assert event is not None
    return event


def _lock_event(db: Session) -> Event:
    """Return the Event row, locked for the rest of the transaction.

    The no-op UPDATE takes the write lock straight away on both Postgres (row lock)
    and SQLite (database write lock), so concurrent organiser actions queue up.
    """
    get_event(db)
    db.execute(update(Event).where(Event.id == 1).values(id=Event.id))
    event = db.scalar(select(Event).where(Event.id == 1).with_for_update().execution_options(populate_existing=True))
    assert event is not None
    return event


def _lock_unlocked_event(db: Session) -> Event:
    event = _lock_event(db)
    if event.is_locked:
        db.rollback()
        raise ServiceError("The draw is locked. Reset it before changing participants or exclusions.")
    return event


def update_event(db: Session, *, title: str, budget: str, exchange_date: str, note: str) -> Event:
    event = _lock_event(db)
    event.title = title.strip()[:120] or DEFAULT_TITLE
    event.budget = budget.strip()[:60]
    event.exchange_date = exchange_date.strip()[:60]
    event.note = note.strip()[:1000]
    db.commit()
    return event


# --------------------------------------------------------------------------- participants


@dataclass
class ImportResult:
    added: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def parse_participant_lines(text: str) -> list[tuple[str, str] | str]:
    """Parse lines like 'Name, email', 'Name <email>', 'email, Name' or 'Name<TAB>email'.

    Returns (name, email) tuples, or the raw line when it cannot be parsed.
    """
    parsed: list[tuple[str, str] | str] = []
    for raw in text.splitlines():
        line = raw.strip().strip("\ufeff")
        if not line:
            continue
        matches = EMAIL_RE.findall(line)
        if len(matches) != 1:
            parsed.append(line)
            continue
        email = normalise_email(matches[0])
        name = line.replace(matches[0], " ")
        name = re.sub(r"[<>,;\t|\"]+", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        if not name:
            parsed.append(line)
            continue
        parsed.append((name[:120], email))
    return parsed


def add_participants(db: Session, settings: Settings, text: str) -> ImportResult:
    _lock_unlocked_event(db)
    result = ImportResult()
    existing = set(db.scalars(select(Participant.email)))
    for item in parse_participant_lines(text):
        if isinstance(item, str):
            result.skipped.append(f"{item[:80]} (needs one name and one email)")
            continue
        name, email = item
        if not email.endswith(settings.domain_suffix):
            result.skipped.append(f"{email} (not a {settings.domain_suffix} address)")
            continue
        if email in existing:
            result.skipped.append(f"{email} (already on the list)")
            continue
        if len(existing) >= MAX_PARTICIPANTS:
            result.skipped.append(f"{email} (list is full at {MAX_PARTICIPANTS})")
            continue
        db.add(Participant(name=name, email=email))
        existing.add(email)
        result.added.append(name)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ServiceError("The list changed while saving. Please paste again.") from exc
    logger.info("Participants imported", extra={"added": len(result.added), "skipped": len(result.skipped)})
    return result


def delete_participant(db: Session, participant_id: int) -> None:
    _lock_unlocked_event(db)
    participant = db.get(Participant, participant_id)
    if participant is None:
        db.rollback()
        raise ServiceError("That participant was already removed.")
    db.execute(
        delete(Exclusion).where((Exclusion.person_a_id == participant_id) | (Exclusion.person_b_id == participant_id))
    )
    db.delete(participant)
    db.commit()


def list_participants(db: Session) -> list[Participant]:
    return list(db.scalars(select(Participant).order_by(func.lower(Participant.name), Participant.id)))


def find_participant(db: Session, email: str) -> Participant | None:
    return db.scalar(select(Participant).where(Participant.email == normalise_email(email)))


# --------------------------------------------------------------------------- exclusions


def add_exclusion(db: Session, a_id: int, b_id: int) -> None:
    _lock_unlocked_event(db)
    if a_id == b_id:
        db.rollback()
        raise ServiceError("Pick two different people.")
    if db.get(Participant, a_id) is None or db.get(Participant, b_id) is None:
        db.rollback()
        raise ServiceError("One of those participants no longer exists.")
    low, high = sorted((a_id, b_id))
    if db.scalar(select(Exclusion).where(Exclusion.person_a_id == low, Exclusion.person_b_id == high)):
        db.rollback()
        raise ServiceError("That pair is already excluded.")
    db.add(Exclusion(person_a_id=low, person_b_id=high))
    db.commit()


def delete_exclusion(db: Session, exclusion_id: int) -> None:
    _lock_unlocked_event(db)
    exclusion = db.get(Exclusion, exclusion_id)
    if exclusion is not None:
        db.delete(exclusion)
    db.commit()


def list_exclusions(db: Session) -> list[Exclusion]:
    return list(db.scalars(select(Exclusion).order_by(Exclusion.id)))


# --------------------------------------------------------------------------- draw


def lock_and_generate(db: Session) -> int:
    event = _lock_event(db)
    if event.is_locked:
        db.rollback()
        raise ServiceError("The draw is already locked.")
    ids = list(db.scalars(select(Participant.id)))
    blocked = [(e.person_a_id, e.person_b_id) for e in db.scalars(select(Exclusion))]
    try:
        pairs = generate_pairs(ids, blocked)
    except DrawError as exc:
        db.rollback()
        raise ServiceError(str(exc)) from exc

    db.execute(delete(Assignment))
    db.add_all(Assignment(giver_id=g, receiver_id=r) for g, r in pairs.items())
    event.locked_at = utcnow()
    db.commit()
    logger.info("Draw locked and generated", extra={"participants": len(pairs)})
    return len(pairs)


def reset_draw(db: Session, *, force: bool) -> None:
    event = _lock_event(db)
    revealed = db.scalar(select(func.count()).select_from(Participant).where(Participant.revealed_at.is_not(None))) or 0
    if revealed and not force:
        db.rollback()
        raise ServiceError(f"{revealed} people have already seen their name. Type RESET to confirm a full redraw.")
    db.execute(delete(Assignment))
    db.execute(update(Participant).values(revealed_at=None))
    event.locked_at = None
    db.commit()
    logger.warning("Draw reset", extra={"already_revealed": revealed})


def wipe_everything(db: Session) -> None:
    event = _lock_event(db)
    for model in (Assignment, Exclusion, LoginCode, Participant):
        db.execute(delete(model))
    event.title, event.budget, event.exchange_date, event.note, event.locked_at = DEFAULT_TITLE, "", "", "", None
    db.commit()
    logger.warning("All data wiped")


@dataclass(frozen=True)
class DrawStatus:
    total: int
    revealed: int
    locked: bool


def draw_status(db: Session) -> DrawStatus:
    total = db.scalar(select(func.count()).select_from(Participant)) or 0
    revealed = db.scalar(select(func.count()).select_from(Participant).where(Participant.revealed_at.is_not(None))) or 0
    return DrawStatus(total=total, revealed=revealed, locked=get_event(db).is_locked)


def reveal(db: Session, participant: Participant) -> Participant:
    """Mark the participant's draw as revealed and return the person they give to."""
    if not get_event(db).is_locked:
        raise ServiceError("The draw has not opened yet. Check back soon.")
    assignment = db.scalar(select(Assignment).where(Assignment.giver_id == participant.id))
    if assignment is None:
        raise ServiceError("You were added after the draw was generated. Please contact the organiser.")
    if participant.revealed_at is None:
        db.execute(
            update(Participant)
            .where(Participant.id == participant.id, Participant.revealed_at.is_(None))
            .values(revealed_at=utcnow())
        )
        db.commit()
        logger.info("Participant revealed draw", extra={"participant_id": participant.id})
    receiver = db.get(Participant, assignment.receiver_id)
    assert receiver is not None
    return receiver


def assignment_for(db: Session, participant: Participant) -> Participant | None:
    """The receiver, only if this participant has already revealed."""
    if participant.revealed_at is None:
        return None
    assignment = db.scalar(select(Assignment).where(Assignment.giver_id == participant.id))
    return db.get(Participant, assignment.receiver_id) if assignment else None


# --------------------------------------------------------------------------- login codes


def can_sign_in(db: Session, settings: Settings, email: str) -> bool:
    return email in settings.admin_email_set or find_participant(db, email) is not None


def request_login_code(db: Session, settings: Settings, sender: EmailSender, raw_email: str) -> str:
    email = normalise_email(raw_email)
    if len(email) > 254 or not EMAIL_RE.fullmatch(email) or not email.endswith(settings.domain_suffix):
        raise ServiceError(f"Please use your {settings.domain_suffix} email address.")
    if not can_sign_in(db, settings, email):
        raise ServiceError("This email is not on the Secret Santa list. Please contact the organiser.")

    now = utcnow()
    recent = list(
        db.scalars(
            select(LoginCode)
            .where(LoginCode.email == email, LoginCode.created_at >= now - timedelta(hours=1))
            .order_by(LoginCode.created_at.desc(), LoginCode.id.desc())
        )
    )
    if recent:
        wait = settings.otp_resend_seconds - int((now - _aware(recent[0].created_at)).total_seconds())
        if wait > 0:
            raise ServiceError(f"A code was just sent. You can request another in {wait} seconds.")
    if len(recent) >= settings.otp_hourly_limit:
        raise ServiceError("Too many codes requested. Please wait an hour and try again.")

    code = generate_code()
    record = LoginCode(
        email=email,
        code_hash=hash_code(settings.secret_key, email, code),
        created_at=now,
        expires_at=now + timedelta(minutes=settings.otp_ttl_minutes),
        attempts=0,
    )
    db.add(record)
    db.commit()

    participant = find_participant(db, email)
    greeting = f"Hi {participant.name}," if participant else "Hi,"
    text = (
        f"{greeting}\n\nYour Secret Santa sign-in code is {code}\n\n"
        f"It expires in {settings.otp_ttl_minutes} minutes. If you did not ask for this, ignore this email."
    )
    html = (
        '<div style="font-family:Georgia,serif;color:#1f3d2b;max-width:420px">'
        f"<p>{_escape(greeting)}</p><p>Your Secret Santa sign-in code is</p>"
        f'<p style="font-size:32px;letter-spacing:8px;font-weight:bold;color:#9e2a2b">{code}</p>'
        f'<p style="color:#5b6b60;font-size:13px">It expires in {settings.otp_ttl_minutes} minutes. '
        "If you did not ask for this, ignore this email.</p></div>"
    )
    try:
        sender.send(OutgoingEmail(to=email, subject=f"Your Secret Santa code: {code}", text=text, html=html))
    except EmailDeliveryError as exc:
        db.delete(record)
        db.commit()
        raise ServiceError(str(exc)) from exc
    return email


def verify_login_code(db: Session, settings: Settings, raw_email: str, raw_code: str) -> str:
    """Accept any unexpired, unused code sent to this email in the last hour.

    Accepting older codes too means a slow email does not lock people out after
    they press "send a new code". Wrong guesses are capped per code and per hour.
    """
    email = normalise_email(raw_email)
    code = re.sub(r"\D", "", raw_code)
    now = utcnow()
    hour_codes = list(
        db.scalars(
            select(LoginCode)
            .where(LoginCode.email == email, LoginCode.created_at >= now - timedelta(hours=1))
            .order_by(LoginCode.created_at.desc(), LoginCode.id.desc())
            .with_for_update()
        )
    )
    if sum(c.attempts for c in hour_codes) >= FAILED_LOGINS_PER_HOUR:
        db.rollback()
        raise ServiceError("Too many wrong attempts. Please wait an hour and try again.")
    live = [c for c in hour_codes if c.consumed_at is None and _aware(c.expires_at) > now]
    if not live:
        db.rollback()
        raise ServiceError("This code has expired. Please request a new one.")
    newest = live[0]
    if newest.attempts >= settings.otp_max_attempts:
        db.rollback()
        raise ServiceError("Too many wrong attempts. Please request a new code.")

    if len(code) == 6 and any(codes_match(settings.secret_key, email, code, c.code_hash) for c in live):
        for c in live:
            c.consumed_at = now
        db.commit()
        logger.info("Login succeeded", extra={"email": email})
        return email

    newest.attempts += 1
    db.commit()
    left = settings.otp_max_attempts - newest.attempts
    if left <= 0:
        raise ServiceError("Too many wrong attempts. Please request a new code.")
    raise ServiceError(f"That code is not right. {left} attempts left.")


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")
    )
