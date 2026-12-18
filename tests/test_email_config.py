"""Email backends, settings parsing and error pages."""

from __future__ import annotations

import json

import httpx
import pytest

from app.config import Settings
from app.emailer import BrevoEmailSender, ConsoleEmailSender, EmailDeliveryError, OutgoingEmail, build_sender

BASE = dict(secret_key="x" * 40, _env_file=None)
MSG = OutgoingEmail(to="a@pravaig.com", subject="Code", text="code is 123456", html="<p>123456</p>")


def _brevo(handler) -> BrevoEmailSender:
    s = Settings(**BASE, email_backend="brevo", brevo_api_key="key-123", email_from_address="santa@example.com")
    return BrevoEmailSender(s, client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_brevo_sends_expected_payload():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers["api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"messageId": "<1@x>"})

    _brevo(handler).send(MSG)
    assert seen["url"] == "https://api.brevo.com/v3/smtp/email"
    assert seen["key"] == "key-123"
    assert seen["body"]["to"] == [{"email": "a@pravaig.com"}]
    assert seen["body"]["sender"] == {"name": "Pravaig Secret Santa", "email": "santa@example.com"}
    assert seen["body"]["htmlContent"] == "<p>123456</p>" and seen["body"]["textContent"] == "code is 123456"


@pytest.mark.parametrize("status", [400, 401, 429, 500])
def test_brevo_errors_raise_friendly_error(status):
    sender = _brevo(lambda r: httpx.Response(status, json={"message": "nope"}))
    with pytest.raises(EmailDeliveryError):
        sender.send(MSG)


def test_brevo_network_error():
    def handler(request):
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(EmailDeliveryError):
        _brevo(handler).send(MSG)


def test_brevo_requires_key_and_sender():
    with pytest.raises(ValueError):
        build_sender(Settings(**BASE, email_backend="brevo", email_from_address="a@b.com"))
    with pytest.raises(ValueError):
        build_sender(Settings(**BASE, email_backend="brevo", brevo_api_key="k", email_from_address=""))


def test_console_is_default_without_key(monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    assert isinstance(build_sender(Settings(**BASE)), ConsoleEmailSender)


def test_brevo_chosen_automatically_when_key_present(monkeypatch):
    monkeypatch.delenv("SANTA_EMAIL_BACKEND", raising=False)
    s = Settings(**BASE, brevo_api_key="k")
    assert s.email_backend == "brevo" and isinstance(build_sender(s), BrevoEmailSender)


def test_secret_derived_from_postgres_url_and_stable():
    a = Settings(_env_file=None, database_url="postgres://u:p@h/db")
    b = Settings(_env_file=None, database_url="postgres://u:p@h/db")
    c = Settings(_env_file=None, database_url="postgres://u:other@h/db")
    assert a.secret_key == b.secret_key != c.secret_key and len(a.secret_key) == 64
    assert "p@h" not in a.secret_key


def test_explicit_secret_wins_and_short_one_fails():
    assert Settings(_env_file=None, database_url="postgres://u:p@h/db", secret_key="z" * 40).secret_key == "z" * 40
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_url="postgres://u:p@h/db", secret_key="short")


def test_sqlite_still_requires_secret(monkeypatch):
    monkeypatch.delenv("SANTA_SECRET_KEY", raising=False)
    with pytest.raises(ValueError):
        Settings(_env_file=None, database_url="sqlite:///x.db")


def test_https_cookies_on_by_default_on_vercel(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert Settings(**BASE).session_https_only is True
    monkeypatch.delenv("VERCEL")
    assert Settings(**BASE).session_https_only is False


def test_default_organisers_are_exactly_giri_sirisha_and_kavya(monkeypatch):
    monkeypatch.delenv("SANTA_ADMIN_EMAILS", raising=False)
    assert Settings(**BASE).admin_email_set == {
        "giritharan.m@pravaig.com", "sirisha.mv@pravaig.com", "kavya.narayanan@pravaig.com"
    }


def test_admin_list_is_normalised():
    s = Settings(**BASE, admin_emails=" A@Pravaig.com , ,b@pravaig.com ")
    assert s.admin_email_set == {"a@pravaig.com", "b@pravaig.com"}


def test_platform_variables(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@host/db?sslmode=require")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "santa.vercel.app")
    monkeypatch.setenv("BREVO_API_KEY", "k")
    for var in ("SANTA_DATABASE_URL", "SANTA_PUBLIC_URL", "SANTA_BREVO_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(secret_key="x" * 40, _env_file=None)
    assert s.database_url == "postgresql+psycopg://u:p@host/db?sslmode=require"
    assert s.public_url == "https://santa.vercel.app"
    assert s.brevo_api_key == "k"


def test_short_secret_rejected():
    with pytest.raises(ValueError):
        Settings(secret_key="short", _env_file=None)


def test_unexpected_error_shows_friendly_page(app):
    from fastapi.testclient import TestClient

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom")

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/boom")
    assert r.status_code == 500 and "Something went wrong" in r.text and "kaboom" not in r.text


def test_security_headers(client):
    r = client.get("/login")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in r.headers["cache-control"]
