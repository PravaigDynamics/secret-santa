"""Shared fixtures. Every app-level test runs on SQLite and, when TEST_POSTGRES_URL is set, on Postgres."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Base
from app.emailer import ConsoleEmailSender
from app.main import create_app

ADMIN = "giritharan.m@pravaig.com"
ADMIN_2 = "sirisha.mv@pravaig.com"
DEMO = [
    ("Giritharan M", "giritharan.m@pravaig.com"),
    ("Monika B", "monika@pravaig.com"),
    ("Sirisha MV", "sirisha.mv@pravaig.com"),
    ("Harmanpreet S", "harmanpreet@pravaig.com"),
    ("Anurag R", "anurag@pravaig.com"),
]
POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")
BACKENDS = ["sqlite"] + (["postgres"] if POSTGRES_URL else [])


@pytest.fixture(params=BACKENDS)
def db_url(request, tmp_path) -> str:
    return f"sqlite:///{tmp_path}/test.db" if request.param == "sqlite" else POSTGRES_URL


def make_settings(db_url: str, **overrides) -> Settings:
    values = dict(
        secret_key="test-secret-key-that-is-long-enough-123",
        database_url=db_url,
        otp_resend_seconds=0,
        otp_hourly_limit=50,
        public_url="",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings(db_url) -> Settings:
    return make_settings(db_url)


@pytest.fixture
def outbox() -> ConsoleEmailSender:
    return ConsoleEmailSender()


@pytest.fixture
def app(settings, outbox):
    application = create_app(settings, email_sender=outbox)
    yield application
    Base.metadata.drop_all(application.state.database.engine)
    application.state.database.engine.dispose()


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db(app):
    session = app.state.database.session_factory()
    yield session
    session.close()


def new_client(app) -> TestClient:
    return TestClient(app)


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    assert match, "csrf token not found"
    return match.group(1)


def last_code(outbox: ConsoleEmailSender, email: str) -> str:
    for message in reversed(outbox.outbox):
        if message.to == email:
            return re.search(r"code is (\d{6})", message.text).group(1)
    raise AssertionError(f"no code sent to {email}")


def request_code(client: TestClient, email: str):
    page = client.get("/login")
    return client.post("/login", data={"email": email, "csrf": csrf_from(page.text)})


def sign_in(client: TestClient, outbox: ConsoleEmailSender, email: str) -> None:
    r = request_code(client, email)
    assert r.status_code == 200 and "Enter your code" in r.text, r.text
    r = client.post("/verify", data={"code": last_code(outbox, email.strip().lower()), "csrf": csrf_from(r.text)})
    assert r.status_code == 200, r.text


def admin_post(client: TestClient, path: str, **data):
    return client.post(path, data={**data, "csrf": csrf_from(client.get("/admin").text)})


def draw(client: TestClient):
    page = client.get("/draw")
    return client.post("/draw", data={"csrf": csrf_from(page.text)}, headers={"X-Requested-With": "fetch"})


@pytest.fixture
def admin(client, outbox):
    """Client signed in as the organiser, with the 5 demo people added."""
    sign_in(client, outbox, ADMIN)
    r = admin_post(client, "/admin/participants", entries="\n".join(f"{n}, {e}" for n, e in DEMO))
    assert "Added 5 people" in r.text
    return client
