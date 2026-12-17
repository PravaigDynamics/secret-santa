"""Sign-in, codes, sessions and access control."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import update

from app.emailer import EmailDeliveryError, EmailSender
from app.main import create_app
from app.models import LoginCode, utcnow
from tests.conftest import ADMIN, ADMIN_2, DEMO, csrf_from, last_code, make_settings, new_client, request_code, sign_in


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_root_redirects_to_login_when_signed_out(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_protected_pages_redirect_to_login(client):
    for path in ("/draw", "/admin"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login", path


def test_outside_domain_rejected(client, outbox):
    for email in ("someone@gmail.com", "x@pravaig.com.evil.io", "x@notpravaig.com", "not-an-email", ""):
        r = request_code(client, email or " ")
        assert r.status_code in (400, 422)
    assert outbox.outbox == []


def test_unknown_pravaig_email_rejected(client, outbox):
    r = request_code(client, "stranger@pravaig.com")
    assert r.status_code == 400 and "not on the Secret Santa list" in r.text
    assert outbox.outbox == []


def test_email_is_case_and_space_insensitive(admin, app, outbox):
    c = new_client(app)
    sign_in(c, outbox, "  MONIKA@Pravaig.COM ")
    assert "Hi Monika B" in c.get("/draw").text


def test_code_with_spaces_is_accepted(admin, app, outbox):
    c = new_client(app)
    r = request_code(c, DEMO[1][1])
    code = last_code(outbox, DEMO[1][1])
    r = c.post("/verify", data={"code": f"{code[:3]} {code[3:]}", "csrf": csrf_from(r.text)})
    assert "Hi Monika B" in r.text


def test_wrong_code_counts_down_then_blocks(admin, app, outbox):
    c = new_client(app)
    r = request_code(c, DEMO[1][1])
    real = last_code(outbox, DEMO[1][1])
    wrong = "111111" if real != "111111" else "222222"
    token = csrf_from(r.text)
    for left in (4, 3, 2, 1):
        r = c.post("/verify", data={"code": wrong, "csrf": token})
        assert r.status_code == 400 and f"{left} attempts left" in r.text
    r = c.post("/verify", data={"code": wrong, "csrf": token})
    assert "Too many wrong attempts" in r.text
    # Even the right code is refused now for this code.
    r = c.post("/verify", data={"code": real, "csrf": token})
    assert "Too many wrong attempts" in r.text
    # A fresh code works.
    c.post("/verify/resend", data={"csrf": token})
    r = c.post("/verify", data={"code": last_code(outbox, DEMO[1][1]), "csrf": token})
    assert "Hi Monika B" in r.text


def test_hourly_failed_attempt_cap(admin, app, outbox):
    c = new_client(app)
    r = request_code(c, DEMO[1][1])
    token = csrf_from(r.text)
    for _ in range(3):
        for _ in range(5):
            c.post("/verify", data={"code": "000000" if last_code(outbox, DEMO[1][1]) != "000000" else "999999", "csrf": token})
        c.post("/verify/resend", data={"csrf": token})
    r = c.post("/verify", data={"code": last_code(outbox, DEMO[1][1]), "csrf": token})
    assert "wait an hour" in r.text


def test_expired_code_rejected(admin, app, outbox, db):
    c = new_client(app)
    r = request_code(c, DEMO[1][1])
    db.execute(update(LoginCode).values(expires_at=utcnow() - timedelta(seconds=1)))
    db.commit()
    r = c.post("/verify", data={"code": last_code(outbox, DEMO[1][1]), "csrf": csrf_from(r.text)})
    assert r.status_code == 400 and "expired" in r.text


def test_code_cannot_be_reused(admin, app, outbox, db, settings):
    import pytest

    from app import services

    services.request_login_code(db, settings, outbox, DEMO[1][1])
    code = last_code(outbox, DEMO[1][1])
    assert services.verify_login_code(db, settings, DEMO[1][1], code) == DEMO[1][1]
    with pytest.raises(services.ServiceError, match="expired"):
        services.verify_login_code(db, settings, DEMO[1][1], code)


def test_code_for_one_person_does_not_work_for_another(admin, app, outbox, db, settings):
    import pytest

    from app import services

    services.request_login_code(db, settings, outbox, DEMO[1][1])
    services.request_login_code(db, settings, outbox, DEMO[3][1])
    monika_code = last_code(outbox, DEMO[1][1])
    if monika_code != last_code(outbox, DEMO[3][1]):
        with pytest.raises(services.ServiceError, match="not right"):
            services.verify_login_code(db, settings, DEMO[3][1], monika_code)


def test_older_unused_code_still_works_after_resend(admin, app, outbox):
    c = new_client(app)
    r = request_code(c, DEMO[1][1])
    first = last_code(outbox, DEMO[1][1])
    token = csrf_from(r.text)
    c.post("/verify/resend", data={"csrf": token})
    r = c.post("/verify", data={"code": first, "csrf": token})
    assert "Hi Monika B" in r.text


def test_resend_cooldown_and_hourly_limit(db_url, outbox):
    app = create_app(make_settings(db_url, otp_resend_seconds=60, otp_hourly_limit=2), email_sender=outbox)
    try:
        c = new_client(app)
        assert request_code(c, ADMIN).status_code == 200
        r = request_code(c, ADMIN)
        assert r.status_code == 400 and "request another in" in r.text
        assert len(outbox.outbox) == 1
    finally:
        from app.db import Base

        Base.metadata.drop_all(app.state.database.engine)


def test_email_failure_shows_message_and_allows_retry(db_url):
    class Failing(EmailSender):
        def send(self, message):
            raise EmailDeliveryError("We could not send the email right now. Please try again in a minute.")

    app = create_app(make_settings(db_url, otp_resend_seconds=60), email_sender=Failing())
    try:
        c = new_client(app)
        r = request_code(c, ADMIN)
        assert r.status_code == 400 and "could not send the email" in r.text
        # The failed code was removed, so the cooldown does not block a retry.
        r = request_code(c, ADMIN)
        assert "could not send the email" in r.text and "request another in" not in r.text
    finally:
        from app.db import Base

        Base.metadata.drop_all(app.state.database.engine)


def test_missing_or_forged_csrf_is_forbidden(client):
    assert client.post("/login", data={"email": ADMIN}).status_code == 403
    client.get("/login")
    assert client.post("/login", data={"email": ADMIN, "csrf": "forged"}).status_code == 403


def test_tampered_session_cookie_is_ignored(client):
    client.cookies.set("santa_session", "eyJlbWFpbCI6ICJnaXJpdGhhcmFuLm1AcHJhdmFpZy5jb20ifQ==.fake.sig")
    r = client.get("/admin", follow_redirects=False)
    assert r.headers["location"] == "/login"


def test_both_organisers_can_open_admin(client, app, outbox):
    for email in (ADMIN, ADMIN_2):
        c = new_client(app)
        sign_in(c, outbox, email)
        page = c.get("/admin")
        assert page.status_code == 200 and "Lock and generate" in page.text


def test_organiser_without_participant_entry_lands_on_admin(client, outbox):
    r = request_code(client, ADMIN_2)
    r = client.post("/verify", data={"code": last_code(outbox, ADMIN_2), "csrf": csrf_from(r.text)})
    assert r.url.path == "/admin"
    # /draw sends them back to the organiser page since they are not playing.
    assert client.get("/draw").url.path == "/admin"


def test_regular_player_sees_no_organiser_controls(admin, app, outbox):
    c = new_client(app)
    sign_in(c, outbox, DEMO[1][1])
    page = c.get("/draw").text
    assert 'href="/admin"' not in page and "Organiser" not in page
    r = c.get("/admin")
    assert r.status_code == 403 and "Only the organiser" in r.text
    for path in ("/admin/lock", "/admin/wipe", "/admin/reset", "/admin/participants", "/admin/event"):
        assert c.post(path, data={"csrf": csrf_from(page), "confirm": "WIPE"}).status_code == 403, path


def test_removed_participant_is_signed_out(admin, app, outbox, db):
    c = new_client(app)
    sign_in(c, outbox, DEMO[4][1])
    from app import services

    pid = services.find_participant(db, DEMO[4][1]).id
    admin_html = admin.get("/admin").text
    admin.post(f"/admin/participants/{pid}/delete", data={"csrf": csrf_from(admin_html)})
    assert c.get("/draw").url.path == "/login"


def test_logout_clears_session(admin):
    page = admin.get("/admin")
    r = admin.post("/logout", data={"csrf": csrf_from(page.text)})
    assert r.url.path == "/login"
    assert admin.get("/admin", follow_redirects=False).headers["location"] == "/login"


def test_verify_without_pending_email_redirects(client):
    assert client.get("/verify").url.path == "/login"
