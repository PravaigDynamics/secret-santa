"""ORM models."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Event(Base):
    """Single-row table holding the exchange details and draw state."""

    __tablename__ = "event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    title: Mapped[str] = mapped_column(String(120), default="Pravaig Secret Santa")
    budget: Mapped[str] = mapped_column(String(60), default="")
    exchange_date: Mapped[str] = mapped_column(String(60), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def is_locked(self) -> bool:
        return self.locked_at is not None


class Participant(Base):
    __tablename__ = "participant"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    assignment: Mapped[Assignment | None] = relationship(
        back_populates="giver",
        foreign_keys="Assignment.giver_id",
        uselist=False,
        cascade="all, delete-orphan",
    )


class Assignment(Base):
    __tablename__ = "assignment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    giver_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"), unique=True)
    receiver_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"), unique=True)

    giver: Mapped[Participant] = relationship(foreign_keys=[giver_id], back_populates="assignment")
    receiver: Mapped[Participant] = relationship(foreign_keys=[receiver_id])

    __table_args__ = (CheckConstraint("giver_id <> receiver_id", name="ck_no_self_assignment"),)


class Exclusion(Base):
    """Two people who must not draw each other (either direction). Stored with person_a_id < person_b_id."""

    __tablename__ = "exclusion"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_a_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"))
    person_b_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"))

    person_a: Mapped[Participant] = relationship(foreign_keys=[person_a_id])
    person_b: Mapped[Participant] = relationship(foreign_keys=[person_b_id])

    __table_args__ = (
        UniqueConstraint("person_a_id", "person_b_id", name="uq_exclusion_pair"),
        CheckConstraint("person_a_id < person_b_id", name="ck_exclusion_order"),
    )


class AccessConfig(Base):
    """Single row holding the group passcode the organiser shares with the link."""

    __tablename__ = "access_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    passcode: Mapped[str] = mapped_column(String(60), default="")


class OrganiserPin(Base):
    """Single row with the hashed PIN organisers use to sign in on any device."""

    __tablename__ = "organiser_pin"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    pin_hash: Mapped[str] = mapped_column(String(64), default="")


class DeviceClaim(Base):
    """Binds an email to the first device that signed in with it."""

    __tablename__ = "device_claim"

    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginFailure(Base):
    __tablename__ = "login_failure"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LoginCode(Base):
    """Email sign-in codes. Kept for the optional email mode; unused in passcode mode."""

    __tablename__ = "login_code"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
