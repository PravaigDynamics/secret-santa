"""The participant draw, end to end."""

from __future__ import annotations

from app import services
from tests.conftest import DEMO, admin_post, csrf_from, draw, new_client, player, sign_in


def _chain_is_single_loop(gives_to: dict[str, str]) -> bool:
    start = next(iter(gives_to))
    seen, cur = [], start
    while cur not in seen:
        seen.append(cur)
        cur = gives_to[cur]
    return cur == start and len(seen) == len(gives_to)


def test_draw_waits_until_locked(admin, app, outbox):
    c = new_client(app)
    sign_in(c, outbox, DEMO[1][1])
    page = c.get("/draw").text
    assert "has not opened yet" in page and "Draw my person" not in page.split("draw-ready", 1)[1].split("hidden", 1)[0]
    r = draw(c)
    assert r.status_code == 409 and "not opened yet" in r.json()["error"]


def test_draw_without_javascript_falls_back_to_form(admin, app, outbox):
    admin_post(admin, "/admin/lock")
    c = new_client(app)
    sign_in(c, outbox, DEMO[1][1])
    r = c.post("/draw", data={"csrf": csrf_from(c.get("/draw").text)})
    assert "You are the Secret Santa for" in r.text and 'data-receiver>' in r.text
    assert 'data-receiver></p>' not in r.text


def test_full_demo_round(admin, app, outbox):
    r = admin_post(admin, "/admin/lock")
    assert "5 pairs generated" in r.text and "Draw open" in r.text

    names = {e: n for n, e in DEMO}
    gives_to: dict[str, str] = {}
    for _name, email in DEMO:
        c = player(app, admin, email)
        assert "Draw my person" in c.get("/draw").text
        r = draw(c)
        assert r.status_code == 200
        receiver = r.json()["receiver"]
        assert receiver != names[email]
        gives_to[names[email]] = receiver
        # Drawing again, reloading, or signing in on another device shows the same person.
        assert draw(c).json()["receiver"] == receiver
        assert receiver in c.get("/draw").text
        # Nobody else can open this person's result from another device.
        assert "already signed in" in sign_in(new_client(app), None, email, expect_ok=False).text

    assert sorted(gives_to.values()) == sorted(names.values())
    assert all(gives_to[gives_to[g]] != g for g in gives_to), "two people swapped"
    assert _chain_is_single_loop(gives_to)
    assert "5</span><span class=\"stat-label\">Have drawn" in admin.get("/admin").text.replace("\n", "").replace("  ", "")


def test_exclusion_respected_end_to_end(admin, app, outbox):
    html = admin.get("/admin").text
    select = html.split('name="person_a"', 1)[1].split("</select>", 1)[0]
    import re

    ids = {name: pid for pid, name in re.findall(r'<option value="(\d+)"[^>]*>([^<]+)</option>', select)}
    admin_post(admin, "/admin/exclusions", person_a=ids["Giritharan M"], person_b=ids["Monika B"])
    admin_post(admin, "/admin/lock")
    for email, banned in ((DEMO[0][1], "Monika B"), (DEMO[1][1], "Giritharan M")):
        assert draw(player(app, admin, email)).json()["receiver"] != banned


def test_forty_people_service_level(app, db, settings):
    services.set_passcode(db, "jingle 2026")
    lines = "\n".join(f"Person {i:02d}, person{i:02d}@pravaig.com" for i in range(40))
    assert len(services.add_participants(db, settings, lines).added) == 40
    people = services.list_participants(db)
    for a, b in zip(people[0:20:2], people[1:20:2]):
        services.add_exclusion(db, a.id, b.id)
    assert services.lock_and_generate(db) == 40
    gives_to = {}
    for p in people:
        gives_to[p.name] = services.reveal(db, p).name
    assert sorted(gives_to) == sorted(gives_to.values())
    assert _chain_is_single_loop(gives_to)
    for a, b in zip(people[0:20:2], people[1:20:2]):
        assert gives_to[a.name] != b.name and gives_to[b.name] != a.name
    assert services.draw_status(db).revealed == 40


def test_unicode_and_long_names(admin, app, outbox):
    admin_post(admin, "/admin/participants", entries=f"Sérgio Ñúñez 李, sergio@pravaig.com\n{'X' * 200}, longname@pravaig.com")
    admin_post(admin, "/admin/lock")
    c = new_client(app)
    sign_in(c, outbox, "sergio@pravaig.com")
    assert "Hi Sérgio Ñúñez 李" in c.get("/draw").text
    assert draw(c).status_code == 200
