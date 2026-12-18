"""Adding people after the draw is locked."""

from __future__ import annotations

from sqlalchemy import select

from app import services
from app.draw import is_single_loop
from app.models import Assignment
from tests.conftest import DEMO, admin_post, draw, player


def _pairs(db) -> dict[int, int]:
    db.expire_all()
    return {a.giver_id: a.receiver_id for a in db.scalars(select(Assignment))}


def test_late_joiner_keeps_every_seen_name(admin, app, db):
    admin_post(admin, "/admin/lock")
    seen = {}
    for _name, email in DEMO[:3]:  # three people draw before the newcomer arrives
        seen[email] = draw(player(app, admin, email)).json()["receiver"]

    r = admin_post(admin, "/admin/late-joiners", entries="Late Person, late.person@pravaig.com")
    assert "Added Late Person to the draw" in r.text and "Players (6)" in r.text

    pairs = _pairs(db)
    assert len(pairs) == 6 and is_single_loop(pairs)
    assert all(g != r for g, r in pairs.items())

    # Everyone who already drew sees exactly the same name.
    for email, name in seen.items():
        c = player(app, admin, email) if email == DEMO[0][1] else None
        if c is not None:
            assert name in c.get("/draw").text
    for email, name in seen.items():
        p = services.find_participant(db, email)
        assert db.get(type(p), pairs[p.id]).name == name

    # The newcomer can sign in and draw someone other than themselves.
    newbie = player(app, admin, "late.person@pravaig.com")
    got = draw(newbie).json()["receiver"]
    assert got != "Late Person"
    # And exactly one person now gifts the newcomer.
    newcomer_id = services.find_participant(db, "late.person@pravaig.com").id
    assert list(pairs.values()).count(newcomer_id) == 1


def test_many_late_joiners_stay_a_single_loop(admin, app, db):
    admin_post(admin, "/admin/lock")
    lines = "\n".join(f"Late {i}, late{i}@pravaig.com" for i in range(10))
    assert "Added Late 0" in admin_post(admin, "/admin/late-joiners", entries=lines).text
    pairs = _pairs(db)
    assert len(pairs) == 15 and is_single_loop(pairs)


def test_late_joiner_refused_when_everyone_has_drawn(admin, app, db):
    admin_post(admin, "/admin/lock")
    for _name, email in DEMO:
        draw(player(app, admin, email))
    before = _pairs(db)
    r = admin_post(admin, "/admin/late-joiners", entries="Too Late, too.late@pravaig.com")
    assert "everyone has already opened their result" in r.text
    assert services.find_participant(db, "too.late@pravaig.com") is None
    assert _pairs(db) == before


def test_late_joiner_respects_exclusions(admin, app, db):
    admin_post(admin, "/admin/lock")
    # Everyone except Monika has drawn, so Monika is the only possible slot.
    for _name, email in DEMO:
        if email != DEMO[1][1]:
            draw(player(app, admin, email))
    admin_post(admin, "/admin/late-joiners", entries="Partner, partner@pravaig.com")
    pairs = _pairs(db)
    monika = services.find_participant(db, DEMO[1][1]).id
    partner = services.find_participant(db, "partner@pravaig.com").id
    assert pairs[monika] == partner and is_single_loop(pairs)


def test_late_joiner_skips_duplicates_and_outsiders(admin, app):
    admin_post(admin, "/admin/lock")
    r = admin_post(admin, "/admin/late-joiners", entries=f"Monika Again, {DEMO[1][1]}\nOut, out@gmail.com")
    assert "already on the list" in r.text and "not a @pravaig.com address" in r.text
    assert "Players (5)" in r.text


def test_late_joiner_needs_locked_draw(admin):
    r = admin_post(admin, "/admin/late-joiners", entries="X Y, xy@pravaig.com")
    assert "not locked yet" in r.text


def test_players_cannot_add_late_joiners(admin, app):
    from tests.conftest import csrf_from

    admin_post(admin, "/admin/lock")
    c = player(app, admin, DEMO[1][1])
    r = c.post("/admin/late-joiners", data={"entries": "Sneaky, sneaky@pravaig.com", "csrf": csrf_from(c.get("/draw").text)})
    assert r.status_code == 403
