"""Startup on Vercel with incomplete settings shows a setup page instead of crashing."""

from __future__ import annotations

import importlib
import os

import pytest
from fastapi.testclient import TestClient

from app import config

ALL_VARS = (
    "SANTA_SECRET_KEY", "DATABASE_URL", "POSTGRES_URL", "SANTA_DATABASE_URL", "SANTA_EMAIL_BACKEND",
    "BREVO_API_KEY", "SANTA_BREVO_API_KEY", "SANTA_EMAIL_FROM_ADDRESS",
)


def _boot(monkeypatch, tmp_path, **env) -> TestClient:
    monkeypatch.chdir(tmp_path)  # no .env file here
    for var in ALL_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("VERCEL", "1")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    config.get_settings.cache_clear()
    import app.asgi as asgi

    module = importlib.reload(asgi)
    return TestClient(module.app)


@pytest.fixture(autouse=True)
def _clear_cache():
    yield
    config.get_settings.cache_clear()


def test_nothing_set_points_at_database(monkeypatch, tmp_path):
    r = _boot(monkeypatch, tmp_path).get("/")
    assert r.status_code == 503 and "DATABASE_URL is not set" in r.text


def test_only_database_and_brevo_key_needed(monkeypatch, tmp_path):
    """The minimal Vercel setup: Neon adds DATABASE_URL, the organiser adds BREVO_API_KEY."""
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("needs TEST_POSTGRES_URL")
    c = _boot(monkeypatch, tmp_path, DATABASE_URL=url.replace("postgresql+psycopg://", "postgres://"), BREVO_API_KEY="x")
    assert "Find out who you are gifting" in c.get("/login").text
    s = config.get_settings()
    assert s.email_backend == "brevo" and s.session_https_only is True and len(s.secret_key) == 64
    assert s.email_from_address == "giritharan.m@pravaig.com"


def test_database_missing(monkeypatch, tmp_path):
    r = _boot(monkeypatch, tmp_path, SANTA_SECRET_KEY="k" * 40).get("/login")
    assert r.status_code == 503 and "DATABASE_URL is not set" in r.text


def test_console_email_refused_on_vercel(monkeypatch, tmp_path):
    url = os.environ.get("TEST_POSTGRES_URL") or "postgresql+psycopg://nobody@127.0.0.1:1/none"
    r = _boot(monkeypatch, tmp_path, SANTA_SECRET_KEY="k" * 40, DATABASE_URL=url).get("/")
    assert r.status_code == 503 and "SANTA_EMAIL_BACKEND must be set to brevo" in r.text


def test_brevo_key_missing(monkeypatch, tmp_path):
    r = _boot(
        monkeypatch, tmp_path, SANTA_SECRET_KEY="k" * 40, DATABASE_URL="postgres://u@h/db", SANTA_EMAIL_BACKEND="brevo"
    ).get("/")
    assert r.status_code == 503 and "BREVO_API_KEY is required" in r.text


def test_unreachable_database(monkeypatch, tmp_path):
    r = _boot(
        monkeypatch, tmp_path,
        SANTA_SECRET_KEY="k" * 40,
        DATABASE_URL="postgres://nobody@127.0.0.1:1/none",
        SANTA_EMAIL_BACKEND="brevo",
        BREVO_API_KEY="x",
        SANTA_EMAIL_FROM_ADDRESS="santa@example.com",
    ).get("/")
    assert r.status_code == 503 and "Could not connect to the database" in r.text
    assert "nobody@127.0.0.1" not in r.text  # connection details never shown


def test_fully_configured_boots(monkeypatch, tmp_path):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("needs TEST_POSTGRES_URL")
    c = _boot(
        monkeypatch, tmp_path,
        SANTA_SECRET_KEY="k" * 40,
        DATABASE_URL=url.replace("postgresql+psycopg://", "postgres://"),
        SANTA_EMAIL_BACKEND="brevo",
        BREVO_API_KEY="x",
        SANTA_EMAIL_FROM_ADDRESS="santa@example.com",
    )
    assert c.get("/healthz").json() == {"status": "ok"}
    assert "Find out who you are gifting" in c.get("/login").text
