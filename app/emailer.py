"""Outbound email backends."""

from __future__ import annotations

import logging
import smtplib
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(RuntimeError):
    pass


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str


class EmailSender(ABC):
    @abstractmethod
    def send(self, message: OutgoingEmail) -> None: ...


class ConsoleEmailSender(EmailSender):
    """Development backend: writes the email to the log and keeps it in memory."""

    def __init__(self) -> None:
        self.outbox: list[OutgoingEmail] = []

    def send(self, message: OutgoingEmail) -> None:
        self.outbox.append(message)
        logger.info("Email (console backend)", extra={"to": message.to, "subject": message.subject, "body": message.text})


class SmtpEmailSender(EmailSender):
    def __init__(self, settings: Settings) -> None:
        if not (settings.smtp_host and settings.smtp_from):
            raise ValueError("SANTA_SMTP_HOST and SANTA_SMTP_FROM are required for the smtp backend.")
        self._s = settings

    def send(self, message: OutgoingEmail) -> None:
        msg = EmailMessage()
        msg["From"] = self._s.smtp_from
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg.set_content(message.text)
        msg.add_alternative(message.html, subtype="html")

        context = ssl.create_default_context()
        try:
            if self._s.smtp_use_ssl:
                server: smtplib.SMTP = smtplib.SMTP_SSL(
                    self._s.smtp_host, self._s.smtp_port, timeout=self._s.smtp_timeout_seconds, context=context
                )
            else:
                server = smtplib.SMTP(self._s.smtp_host, self._s.smtp_port, timeout=self._s.smtp_timeout_seconds)
                server.starttls(context=context)
            with server:
                if self._s.smtp_username:
                    server.login(self._s.smtp_username, self._s.smtp_password)
                server.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            logger.exception("SMTP delivery failed", extra={"to": message.to})
            raise EmailDeliveryError("We could not send the email right now. Please try again in a minute.") from exc
        logger.info("Email sent", extra={"to": message.to, "subject": message.subject})


class BrevoEmailSender(EmailSender):
    """Sends through Brevo's transactional email HTTP API (works on serverless hosts)."""

    ENDPOINT = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        if not settings.brevo_api_key:
            raise ValueError("BREVO_API_KEY is required for the brevo email backend.")
        if not settings.email_from_address:
            raise ValueError("SANTA_EMAIL_FROM_ADDRESS is required for the brevo email backend.")
        self._s = settings
        self._client = client or httpx.Client(timeout=settings.email_timeout_seconds)

    def send(self, message: OutgoingEmail) -> None:
        payload = {
            "sender": {"name": self._s.email_from_name, "email": self._s.email_from_address},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "htmlContent": message.html,
            "textContent": message.text,
        }
        try:
            response = self._client.post(
                self.ENDPOINT,
                json=payload,
                headers={"api-key": self._s.brevo_api_key, "accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            logger.exception("Brevo request failed", extra={"to": message.to})
            raise EmailDeliveryError("We could not send the email right now. Please try again in a minute.") from exc
        if response.status_code not in (200, 201, 202):
            logger.error(
                "Brevo rejected email",
                extra={"to": message.to, "status": response.status_code, "body": response.text[:500]},
            )
            raise EmailDeliveryError("We could not send the email right now. Please tell the organiser.")
        logger.info("Email sent", extra={"to": message.to, "provider": "brevo"})


def build_sender(settings: Settings) -> EmailSender:
    if settings.email_backend == "brevo":
        return BrevoEmailSender(settings)
    if settings.email_backend == "smtp":
        return SmtpEmailSender(settings)
    return ConsoleEmailSender()
