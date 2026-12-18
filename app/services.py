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
from app.models import (
    AccessConfig,
    Assignment,
    DeviceClaim,
    Event,
    Exclusion,
    LoginCode,
    LoginFailure,
    OrganiserPin,
    Participant,
    utcnow,
)
from app.security import codes_match, generate_code, hash_code, hash_token, new_device_token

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


def name_from_email(email: str) -> str:
    """kavya.narayanan@x -> 'Kavya Narayanan', sirisha.mv@x -> 'Sirisha MV'."""
    local = email.split("@", 1)[0]
    parts = [p for p in re.split(r"[._\-+]+", re.sub(r"\d+", " ", local)) if p.strip()]
    words = [p.upper() if len(p) <= 2 else p.capitalize() for p in (w.strip() for w in parts)]
    return " ".join(words) or local


def parse_participant_lines(text: str) -> list[tuple[str, str] | str]:
    """Parse lines like 'Name, email', 'Name <email>', 'email, Name', 'Name<TAB>email' or just 'email'.

    A line holding only emails (one or several) adds each, with the name taken from the email.
    Returns (name, email) tuples, or the raw line when it cannot be parsed.
    """
    parsed: list[tuple[str, str] | str] = []
    for raw in text.splitlines():
        line = raw.strip().strip("\ufeff")
        if not line:
            continue
        matches = EMAIL_RE.findall(line)
        rest = line
        for m in matches:
            rest = rest.replace(m, " ")
        rest = re.sub(r"[<>,;\t|\"]+", " ", rest)
        name = re.sub(r"\s+", " ", rest).strip()
        if not matches:
            parsed.append(line)
        elif not name:
            parsed.extend((name_from_email(normalise_email(m))[:120], normalise_email(m)) for m in matches)
        elif len(matches) == 1:
            parsed.append((name[:120], normalise_email(matches[0])))
        else:
            parsed.append(line)  # a name with several emails is ambiguous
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


def add_late_joiners(db: Session, settings: Settings, text: str) -> ImportResult:
    """Add people after the draw is locked without changing any name already seen.

    Each newcomer N is spliced into the loop A -> B as A -> N -> B, where A is a
    random person who has not revealed yet. Only A's unseen pair changes, the loop
    stays a single cycle, and exclusions are respected.
    """
    import random

    event = _lock_event(db)
    if not event.is_locked:
        db.rollback()
        raise ServiceError("The draw is not locked yet. Use Add to list instead.")
    result = ImportResult()
    existing = set(db.scalars(select(Participant.email)))
    blocked = {frozenset((e.person_a_id, e.person_b_id)) for e in db.scalars(select(Exclusion))}
    rng = random.SystemRandom()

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

        newcomer = Participant(name=name, email=email)
        db.add(newcomer)
        db.flush()
        candidates = list(
            db.scalars(
                select(Assignment)
                .join(Participant, Participant.id == Assignment.giver_id)
                .where(Participant.revealed_at.is_(None), Participant.id != newcomer.id)
            )
        )
        rng.shuffle(candidates)
        slot = next(
            (
                a
                for a in candidates
                if frozenset((a.giver_id, newcomer.id)) not in blocked
                and frozenset((newcomer.id, a.receiver_id)) not in blocked
            ),
            None,
        )
        if slot is None:
            db.rollback()
            raise ServiceError(
                f"Could not add {name}: everyone has already opened their result, so adding someone would change a "
                "name people have seen. Use Reset the draw if you really need to."
            )
        old_receiver = slot.receiver_id
        slot.receiver_id = newcomer.id
        db.flush()  # free old_receiver before reusing it (receiver is unique)
        db.add(Assignment(giver_id=newcomer.id, receiver_id=old_receiver))
        db.flush()
        existing.add(email)
        result.added.append(name)
    db.commit()
    logger.info("Late joiners added", extra={"added": len(result.added)})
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


def rename_participant(db: Session, participant_id: int, name: str) -> str:
    """Fix a display name. Allowed after locking: names never affect the pairs."""
    clean = re.sub(r"[<>]", "", " ".join(name.split()))[:120]
    if not clean:
        raise ServiceError("Name cannot be empty.")
    participant = db.get(Participant, participant_id)
    if participant is None:
        raise ServiceError("That participant was already removed.")
    participant.name = clean
    db.commit()
    return clean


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
    if not get_passcode(db):
        db.rollback()
        raise ServiceError("Set a group passcode first, so people can sign in once you share the link.")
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


def wipe_everything(db: Session, keep_signed_in: frozenset[str] = frozenset()) -> None:
    """Delete people, pairs and sign-ins. Organisers listed in keep_signed_in stay signed in, and the passcode stays."""
    event = _lock_event(db)
    for model in (Assignment, Exclusion, LoginCode, LoginFailure, Participant):
        db.execute(delete(model))
    db.execute(delete(DeviceClaim).where(DeviceClaim.email.not_in(list(keep_signed_in) or [""])))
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


# --------------------------------------------------------------------------- passcode sign-in

MAX_PASSCODE_FAILURES_PER_HOUR = 10


def get_passcode(db: Session) -> str:
    config = db.get(AccessConfig, 1)
    return config.passcode if config else ""


def set_passcode(db: Session, value: str, settings: Settings | None = None) -> str:
    _lock_event(db)
    passcode = " ".join(value.split())[:60]
    if passcode and len(passcode) < 4:
        db.rollback()
        raise ServiceError("Use a passcode of at least 4 characters.")
    if passcode and settings is not None and _pin_matches(db, settings, passcode):
        db.rollback()
        raise ServiceError("The group passcode must be different from the organiser PIN.")
    config = db.get(AccessConfig, 1)
    if config is None:
        db.add(AccessConfig(id=1, passcode=passcode))
    else:
        config.passcode = passcode
    db.commit()
    return passcode


def _passcode_matches(expected: str, given: str) -> bool:
    import hmac

    a = " ".join(expected.split()).lower().encode()
    b = " ".join(given.split()).lower().encode()
    return hmac.compare_digest(a, b)


def sign_in_with_passcode(
    db: Session, settings: Settings, raw_email: str, passcode: str, device_tokens: dict[str, str]
) -> tuple[str, str]:
    """Check email and passcode and bind the email to this device.

    Returns (email, device_token). The token must be kept in the device's session;
    without it the same email cannot sign in again from anywhere else.
    """
    email = normalise_email(raw_email)
    if len(email) > 254 or not EMAIL_RE.fullmatch(email) or not email.endswith(settings.domain_suffix):
        raise ServiceError(f"Please use your {settings.domain_suffix} email address.")
    is_organiser = email in settings.admin_email_set

    if is_organiser and organiser_pin_is_set(db):
        # Organisers use their PIN and may sign in on any number of devices.
        _check_failures(db, email)
        if not _pin_matches(db, settings, passcode):
            db.add(LoginFailure(email=email, created_at=utcnow()))
            db.commit()
            raise ServiceError("That organiser PIN is not right.")
        logger.info("Organiser signed in with PIN", extra={"email": email})
        return email, organiser_session_token(db)

    participant = find_participant(db, email)
    if participant is None and not is_organiser:
        raise ServiceError("This email is not on the Secret Santa list. Please check the spelling or contact the organiser.")

    now = utcnow()
    _check_failures(db, email)

    expected = get_passcode(db)
    if expected:
        if not _passcode_matches(expected, passcode):
            db.add(LoginFailure(email=email, created_at=now))
            db.commit()
            raise ServiceError("That passcode is not right. Check the message from the organiser.")
    elif not is_organiser:
        raise ServiceError("Sign-in has not opened yet. Wait for the organiser to share the passcode.")

    existing_token = device_tokens.get(email, "")
    claim = db.get(DeviceClaim, email)
    if claim is not None:
        if existing_token and claim.token_hash == hash_token(existing_token):
            return email, existing_token
        raise ServiceError(
            "This email is already signed in on another device. If that was not you, tell the organiser so they can reset it."
        )

    token = new_device_token()
    db.add(DeviceClaim(email=email, token_hash=hash_token(token), claimed_at=now))
    try:
        db.commit()
    except IntegrityError as exc:  # two devices raced for the same email
        db.rollback()
        raise ServiceError(
            "This email is already signed in on another device. If that was not you, tell the organiser so they can reset it."
        ) from exc
    logger.info("Device claimed", extra={"email": email})
    return email, token


def _check_failures(db: Session, email: str) -> None:
    failures = db.scalar(
        select(func.count()).select_from(LoginFailure).where(
            LoginFailure.email == email, LoginFailure.created_at >= utcnow() - timedelta(hours=1)
        )
    ) or 0
    if failures >= MAX_PASSCODE_FAILURES_PER_HOUR:
        raise ServiceError("Too many wrong attempts for this email. Please wait an hour or ask the other organiser to reset it.")


# Organiser PIN ---------------------------------------------------------------

ORGANISER_TOKEN_PREFIX = "pin:"


def _hash_pin(settings: Settings, pin: str) -> str:
    import hashlib
    import hmac as _hmac

    normalised = " ".join(pin.split()).lower()
    return _hmac.new(settings.secret_key.encode(), f"organiser-pin:{normalised}".encode(), hashlib.sha256).hexdigest()


def _stored_pin_hash(db: Session) -> str:
    row = db.get(OrganiserPin, 1)
    return row.pin_hash if row else ""


def organiser_pin_is_set(db: Session) -> bool:
    return bool(_stored_pin_hash(db))


def _pin_matches(db: Session, settings: Settings, pin: str) -> bool:
    import hmac as _hmac

    stored = _stored_pin_hash(db)
    return bool(stored) and bool(pin.strip()) and _hmac.compare_digest(stored, _hash_pin(settings, pin))


def organiser_session_token(db: Session) -> str:
    """Session token for PIN sign-ins. Changing the PIN signs out every PIN session."""
    return ORGANISER_TOKEN_PREFIX + hash_token(_stored_pin_hash(db))[:32]


def set_organiser_pin(db: Session, settings: Settings, pin: str) -> None:
    _lock_event(db)
    clean = " ".join(pin.split())
    if len(clean) < 6:
        db.rollback()
        raise ServiceError("Use an organiser PIN of at least 6 characters.")
    passcode = get_passcode(db)
    if passcode and _passcode_matches(passcode, clean):
        db.rollback()
        raise ServiceError("The organiser PIN must be different from the group passcode.")
    row = db.get(OrganiserPin, 1)
    if row is None:
        db.add(OrganiserPin(id=1, pin_hash=_hash_pin(settings, clean)))
    else:
        row.pin_hash = _hash_pin(settings, clean)
    db.commit()
    logger.warning("Organiser PIN changed")


def device_claim_is_valid(db: Session, email: str, token: str | None) -> bool:
    if not token:
        return False
    claim = db.get(DeviceClaim, email)
    return claim is not None and claim.token_hash == hash_token(token)


def session_is_valid(db: Session, settings: Settings, email: str, token: str | None) -> bool:
    if not token:
        return False
    if token.startswith(ORGANISER_TOKEN_PREFIX):
        return email in settings.admin_email_set and organiser_pin_is_set(db) and token == organiser_session_token(db)
    return device_claim_is_valid(db, email, token)


def signed_in_emails(db: Session) -> set[str]:
    return set(db.scalars(select(DeviceClaim.email)))


def reset_device(db: Session, raw_email: str) -> None:
    email = normalise_email(raw_email)
    db.execute(delete(DeviceClaim).where(DeviceClaim.email == email))
    db.execute(delete(LoginFailure).where(LoginFailure.email == email))
    db.commit()
    logger.warning("Device sign-in reset", extra={"email": email})


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")
    )
