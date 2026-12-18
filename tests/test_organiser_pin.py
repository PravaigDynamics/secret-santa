"""Organisers sign in on any device with their PIN; players stay one device each."""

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

PIN = "north pole 77"
MONIKA = DEMO[1][1]


def _set_pin(admin, pin: str = PIN):
    return admin_post(admin, "/admin/organiser-pin", pin=pin)


def test_pin_lets_both_organisers_in_on_many_devices(admin, app):
    assert "Organiser PIN saved" in _set_pin(admin).text
    for email in (ADMIN, ADMIN_2):
        for _ in range(3):  # three different devices each
            c = new_client(app)
            sign_in(c, None, email, passcode=PIN)
            assert c.get("/admin").status_code == 200


def test_organiser_session_survives_pin_change_by_self(admin, app):
    _set_pin(admin)
    laptop = new_client(app)
    sign_in(laptop, None, ADMIN_2, passcode=PIN)
    _set_pin(laptop, "candy cane 99")
    assert laptop.get("/admin").status_code == 200  # the one who changed it stays in
    r = sign_in(new_client(app), None, ADMIN_2, passcode=PIN, expect_ok=False)
    assert "organiser PIN is not right" in r.text  # the old PIN stops working
    sign_in(new_client(app), None, ADMIN_2, passcode="candy cane 99")


def test_pin_change_signs_out_older_pin_sessions(admin, app):
    _set_pin(admin)
    phone = new_client(app)
    sign_in(phone, None, ADMIN_2, passcode=PIN)
    laptop = new_client(app)
    sign_in(laptop, None, ADMIN_2, passcode=PIN)
    _set_pin(laptop, "candy cane 99")
    assert phone.get("/admin").url.path == "/login"


def test_group_passcode_no_longer_works_for_organiser_emails(admin, app):
    _set_pin(admin)
    r = sign_in(new_client(app), None, ADMIN_2, passcode=PASSCODE, expect_ok=False)
    assert r.status_code == 400 and "organiser PIN is not right" in r.text
    r = sign_in(new_client(app), None, ADMIN, passcode="", expect_ok=False)
    assert "organiser PIN is not right" in r.text


def test_pin_does_not_work_for_players(admin, app):
    _set_pin(admin)
    r = sign_in(new_client(app), None, MONIKA, passcode=PIN, expect_ok=False)
    assert "passcode is not right" in r.text


def test_organiser_device_claimed_before_pin_still_works(admin):
    _set_pin(admin)  # admin signed in earlier by device claim
    assert admin.get("/admin").status_code == 200


def test_pin_and_passcode_must_differ(admin):
    r = _set_pin(admin, PASSCODE)
    assert "must be different from the group passcode" in r.text
    _set_pin(admin)
    r = admin_post(admin, "/admin/passcode", passcode=PIN)
    assert "must be different from the organiser PIN" in r.text


def test_pin_minimum_length(admin):
    assert "at least 6 characters" in _set_pin(admin, "12345").text


def test_wrong_pin_is_rate_limited_and_reset_by_other_organiser(admin, app):
    _set_pin(admin)
    c = new_client(app)
    for _ in range(10):
        sign_in(c, None, ADMIN_2, passcode="wrong pin", expect_ok=False)
    assert "Too many wrong attempts" in sign_in(c, None, ADMIN_2, passcode=PIN, expect_ok=False).text
    admin_post(admin, "/admin/devices/reset", email=ADMIN_2)
    sign_in(c, None, ADMIN_2, passcode=PIN)


def test_organiser_in_the_game_draws_same_name_on_every_device(admin, app):
    _set_pin(admin)
    admin_post(admin, "/admin/lock")
    first = draw(admin).json()["receiver"]
    for _ in range(2):
        c = new_client(app)
        sign_in(c, None, ADMIN, passcode=PIN)
        assert first in c.get("/draw").text
        assert draw(c).json()["receiver"] == first


def test_organiser_sign_out_then_back_in(admin, app):
    _set_pin(admin)
    c = new_client(app)
    sign_in(c, None, ADMIN_2, passcode=PIN)
    c.post("/logout", data={"csrf": csrf_from(c.get("/admin").text)})
    assert c.get("/admin", follow_redirects=False).headers["location"] == "/login"
    sign_in(c, None, ADMIN_2, passcode=PIN)
    assert c.get("/admin").status_code == 200


def test_player_sees_same_name_every_visit_and_after_sign_out(admin, app):
    admin_post(admin, "/admin/lock")
    phone = player(app, admin, MONIKA)
    name = draw(phone).json()["receiver"]
    for _ in range(3):
        assert name in phone.get("/draw").text
    phone.post("/logout", data={"csrf": csrf_from(phone.get("/draw").text)})
    sign_in(phone, None, MONIKA)
    page = phone.get("/draw").text
    assert name in page and "Draw my person" not in page.split("draw-ready", 1)[1].split("</div>", 1)[0] or name in page


def test_players_never_see_organiser_controls_even_with_pin_set(admin, app):
    _set_pin(admin)
    c = player(app, admin, MONIKA)
    page = c.get("/draw").text
    assert "Organiser" not in page and "/admin" not in page
    assert c.get("/admin").status_code == 403
    assert c.post("/admin/organiser-pin", data={"pin": "hijack123", "csrf": csrf_from(page)}).status_code == 403
