"""Passcode sign-in, one-device lock, organiser access and sessions."""

from __future__ import annotations

from tests.conftest import (
    ADMIN,
    ADMIN_2,
    DEMO,
    PASSCODE,
    admin_post,
    csrf_from,
    draw,
    new_client,
    player,
    sign_in,
)

MONIKA = DEMO[1][1]


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_signed_out_redirects(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    for path in ("/draw", "/admin"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login", path


def test_old_verify_link_goes_to_login(client):
    assert client.get("/verify").url.path == "/login"


def test_outside_domain_rejected(admin, app):
    c = new_client(app)
    for email in ("someone@gmail.com", "x@pravaig.com.evil.io", "x@notpravaig.com", "not-an-email"):
        r = sign_in(c, None, email, expect_ok=False)
        assert r.status_code == 400 and "@pravaig.com" in r.text, email


def test_unknown_pravaig_email_rejected(admin, app):
    r = sign_in(new_client(app), None, "stranger@pravaig.com", expect_ok=False)
    assert r.status_code == 400 and "not on the Secret Santa list" in r.text


def test_players_cannot_sign_in_before_passcode_is_set(client, app):
    sign_in(client, None, ADMIN, passcode="")  # organiser can, with no passcode set
    admin_post(client, "/admin/participants", entries="Monika B, monika@pravaig.com")
    r = sign_in(new_client(app), None, MONIKA, passcode="anything", expect_ok=False)
    assert r.status_code == 400 and "has not opened yet" in r.text


def test_wrong_passcode_rejected(admin, app):
    r = sign_in(new_client(app), None, MONIKA, passcode="wrong", expect_ok=False)
    assert r.status_code == 400 and "passcode is not right" in r.text


def test_passcode_is_case_and_space_insensitive(admin, app):
    c = new_client(app)
    sign_in(c, None, "  MONIKA@Pravaig.COM ", passcode="  jingle   2026 ")
    assert "Hi Monika B" in c.get("/draw").text


def test_organisers_need_passcode_once_it_is_set(admin, app):
    r = sign_in(new_client(app), None, ADMIN_2, passcode="", expect_ok=False)
    assert "passcode is not right" in r.text
    c = new_client(app)
    sign_in(c, None, ADMIN_2)
    assert c.get("/admin").status_code == 200


def test_passcode_guessing_is_rate_limited(admin, app):
    c = new_client(app)
    for _ in range(10):
        sign_in(c, None, MONIKA, passcode="guess", expect_ok=False)
    r = sign_in(c, None, MONIKA, expect_ok=False)  # even the right passcode now
    assert "Too many wrong passcodes" in r.text


def test_one_device_per_email(admin, app):
    phone = new_client(app)
    sign_in(phone, None, MONIKA)
    intruder = new_client(app)
    r = sign_in(intruder, None, MONIKA, expect_ok=False)
    assert r.status_code == 400 and "already signed in on another device" in r.text
    # The intruder never gets the draw page.
    assert intruder.get("/draw", follow_redirects=False).headers["location"] == "/login"


def test_organiser_account_cannot_be_taken_from_another_device(admin, app):
    r = sign_in(new_client(app), None, ADMIN, expect_ok=False)
    assert "already signed in on another device" in r.text


def test_same_device_can_sign_out_and_back_in(admin, app):
    phone = new_client(app)
    sign_in(phone, None, MONIKA)
    phone.post("/logout", data={"csrf": csrf_from(phone.get("/draw").text)})
    assert phone.get("/draw", follow_redirects=False).headers["location"] == "/login"
    sign_in(phone, None, MONIKA)
    assert "Hi Monika B" in phone.get("/draw").text


def test_one_device_can_hold_two_people(admin, app):
    shared = new_client(app)
    sign_in(shared, None, MONIKA)
    sign_in(shared, None, DEMO[3][1])
    assert "Hi Harmanpreet S" in shared.get("/draw").text
    sign_in(shared, None, MONIKA)
    assert "Hi Monika B" in shared.get("/draw").text


def test_organiser_reset_moves_person_to_new_device(admin, app):
    old_phone = new_client(app)
    sign_in(old_phone, None, MONIKA)
    admin_post(admin, "/admin/lock")
    first = draw(old_phone).json()["receiver"]

    r = admin_post(admin, "/admin/devices/reset", email=MONIKA)
    assert f"{MONIKA} can now sign in again" in r.text
    # The old device is signed out straight away.
    assert old_phone.get("/draw").url.path == "/login"
    new_phone = new_client(app)
    sign_in(new_phone, None, MONIKA)
    # Same person as before: a reset never changes the draw.
    assert first in new_phone.get("/draw").text


def test_reset_also_clears_failed_attempts(admin, app):
    c = new_client(app)
    for _ in range(10):
        sign_in(c, None, MONIKA, passcode="guess", expect_ok=False)
    admin_post(admin, "/admin/devices/reset", email=MONIKA)
    sign_in(c, None, MONIKA)


def test_organiser_cannot_reset_own_device(admin):
    r = admin_post(admin, "/admin/devices/reset", email=ADMIN)
    assert "cannot reset your own sign-in" in r.text
    assert admin.get("/admin").status_code == 200


def test_other_organiser_can_reset_an_organiser(admin, app):
    sirisha = new_client(app)
    sign_in(sirisha, None, ADMIN_2)
    admin_post(sirisha, "/admin/devices/reset", email=ADMIN)
    assert admin.get("/admin").url.path == "/login"


def test_both_organisers_see_admin(admin, app):
    sirisha = player(app, admin, ADMIN_2)
    for c in (admin, sirisha):
        page = c.get("/admin")
        assert page.status_code == 200 and "Lock and generate" in page.text


def test_organiser_not_playing_lands_on_admin(client, app):
    r = sign_in(client, None, ADMIN_2, passcode="")
    assert r.url.path == "/admin"
    assert client.get("/draw").url.path == "/admin"


def test_regular_player_sees_no_organiser_controls(admin, app):
    c = player(app, admin, MONIKA)
    page = c.get("/draw").text
    assert 'href="/admin"' not in page and "Organiser" not in page
    r = c.get("/admin")
    assert r.status_code == 403 and "Only the organiser" in r.text
    token = csrf_from(page)
    for path in ("/admin/lock", "/admin/wipe", "/admin/reset", "/admin/participants", "/admin/event",
                 "/admin/passcode", "/admin/devices/reset"):
        assert c.post(path, data={"csrf": token, "confirm": "WIPE", "email": ADMIN}).status_code == 403, path


def test_missing_or_forged_csrf_is_forbidden(client):
    assert client.post("/login", data={"email": ADMIN}).status_code == 403
    client.get("/login")
    assert client.post("/login", data={"email": ADMIN, "csrf": "forged"}).status_code == 403


def test_tampered_session_cookie_is_ignored(client):
    client.cookies.set("santa_session", "eyJlbWFpbCI6ICJnaXJpdGhhcmFuLm1AcHJhdmFpZy5jb20ifQ==.fake.sig")
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/login"


def test_removed_participant_is_signed_out(admin, app, db):
    from app import services

    c = player(app, admin, DEMO[4][1])
    pid = services.find_participant(db, DEMO[4][1]).id
    admin_post(admin, f"/admin/participants/{pid}/delete")
    assert c.get("/draw").url.path == "/login"


def test_wipe_keeps_organisers_signed_in_but_signs_out_players(admin, app):
    c = player(app, admin, MONIKA)
    admin_post(admin, "/admin/wipe", confirm="WIPE")
    assert admin.get("/admin").status_code == 200
    assert c.get("/draw").url.path == "/login"
    # Passcode survives the wipe so the real round can start straight away.
    assert f'value="{PASSCODE}"' in admin.get("/admin").text


def test_passcode_validation_and_clearing(admin, app):
    assert "at least 4 characters" in admin_post(admin, "/admin/passcode", passcode="ab").text
    r = admin_post(admin, "/admin/passcode", passcode="")
    assert "Passcode cleared" in r.text
    r = sign_in(new_client(app), None, MONIKA, expect_ok=False)
    assert "has not opened yet" in r.text
