"""Organiser actions: list management, exclusions, lock, reset and wipe."""

from __future__ import annotations

import re

from app import services
from app.services import parse_participant_lines
from tests.conftest import ADMIN, DEMO, PASSCODE, admin_post, csrf_from, draw, new_client, player, sign_in


def _ids(html: str) -> dict[str, int]:
    select = html.split('name="person_a"', 1)[1].split("</select>", 1)[0]
    return {name: int(pid) for pid, name in re.findall(r'<option value="(\d+)"[^>]*>([^<]+)</option>', select)}


def test_parse_formats():
    parsed = parse_participant_lines(
        "\ufeffAnita Rao, anita@pravaig.com\n"
        "Karthik S <Karthik@Pravaig.com>\n"
        "Priya\tpriya@pravaig.com\n"
        "rahul@pravaig.com, Rahul V\n"
        '"Das, Arjun",arjun@pravaig.com\n'
        "just-text\n"
        "noname@pravaig.com\n"
        "Two Emails, a@pravaig.com, b@pravaig.com\n"
        "   \n"
    )
    assert parsed[:5] == [
        ("Anita Rao", "anita@pravaig.com"),
        ("Karthik S", "karthik@pravaig.com"),
        ("Priya", "priya@pravaig.com"),
        ("Rahul V", "rahul@pravaig.com"),
        ("Das Arjun", "arjun@pravaig.com"),
    ]
    assert parsed[5:] == ["just-text", ("Noname", "noname@pravaig.com"), "Two Emails, a@pravaig.com, b@pravaig.com"]


def test_parse_email_only_lines():
    parsed = parse_participant_lines(
        "kavya.narayanan@pravaig.com\n"
        "Sirisha.MV@pravaig.com\n"
        "kenith.anthony@pravaig.com abhilash@pravaig.com, giritharan.m@pravaig.com\n"
        "rahul_k2@pravaig.com\n"
    )
    assert parsed == [
        ("Kavya Narayanan", "kavya.narayanan@pravaig.com"),
        ("Sirisha MV", "sirisha.mv@pravaig.com"),
        ("Kenith Anthony", "kenith.anthony@pravaig.com"),
        ("Abhilash", "abhilash@pravaig.com"),
        ("Giritharan M", "giritharan.m@pravaig.com"),
        ("Rahul K", "rahul_k2@pravaig.com"),
    ]


def test_import_email_only_list_twice_adds_once(admin):
    text = "kavya.narayanan@pravaig.com\nkenith.anthony@pravaig.com\nabhilash@pravaig.com"
    assert "Added 3 people" in admin_post(admin, "/admin/participants", entries=text).text
    r = admin_post(admin, "/admin/participants", entries=text)
    assert "already on the list" in r.text and "Players (8)" in r.text
    assert "Kavya Narayanan" in r.text and "Kenith Anthony" in r.text


def test_import_skips_bad_lines_and_duplicates(admin):
    r = admin_post(
        admin,
        "/admin/participants",
        entries="Outsider, out@gmail.com\nMonika Again, MONIKA@pravaig.com\nNew One, new@pravaig.com\nNew Dup, new@pravaig.com\nrandom words",
    )
    assert "Added 1 people" in r.text
    assert "out@gmail.com (not a @pravaig.com address)" in r.text
    assert "monika@pravaig.com (already on the list)" in r.text
    assert "new@pravaig.com (already on the list)" in r.text
    assert "random words (needs one name and one email)" in r.text
    assert "Players (6)" in r.text


def test_empty_import(admin):
    r = admin_post(admin, "/admin/participants", entries="   \n  ")
    assert "Nothing to add" in r.text


def test_names_are_html_escaped_everywhere(admin, app, outbox):
    # Layer 1: the importer drops markup characters from names.
    admin_post(admin, "/admin/participants", entries='<img src=x onerror=alert(1)>, evil@pravaig.com')
    dash = admin.get("/admin").text
    assert "<img src=x" not in dash
    # Layer 2: whatever is stored is escaped by the templates.
    admin_post(admin, "/admin/participants", entries="O'Brien & Co, obrien@pravaig.com")
    dash = admin.get("/admin").text
    assert "O&#39;Brien &amp; Co" in dash and "O'Brien & Co" not in dash
    c = new_client(app)
    sign_in(c, outbox, "obrien@pravaig.com")
    page = c.get("/draw").text
    assert "Hi O&#39;Brien &amp; Co" in page


def test_event_details_saved_and_escaped(admin, app, outbox):
    admin_post(admin, "/admin/event", title="Pravaig Santa 2026", budget="Rs 500", exchange_date="24 Dec", note="<b>Bring</b> wrapping")
    c = new_client(app)
    sign_in(c, outbox, DEMO[1][1])
    page = c.get("/draw").text
    assert "Pravaig Santa 2026" in page and "Rs 500" in page and "24 Dec" in page
    assert "&lt;b&gt;Bring&lt;/b&gt; wrapping" in page


def test_remove_participant_also_removes_their_exclusions(admin, db):
    ids = _ids(admin.get("/admin").text)
    admin_post(admin, "/admin/exclusions", person_a=ids["Giritharan M"], person_b=ids["Monika B"])
    assert "Giritharan M and Monika B" in admin.get("/admin").text
    r = admin_post(admin, f"/admin/participants/{ids['Monika B']}/delete")
    assert "Participant removed" in r.text and "Giritharan M and Monika B" not in r.text
    r = admin_post(admin, f"/admin/participants/{ids['Monika B']}/delete")
    assert "already removed" in r.text


def test_exclusion_validation(admin):
    ids = _ids(admin.get("/admin").text)
    assert "two different people" in admin_post(admin, "/admin/exclusions", person_a=ids["Anurag R"], person_b=ids["Anurag R"]).text
    admin_post(admin, "/admin/exclusions", person_a=ids["Anurag R"], person_b=ids["Monika B"])
    r = admin_post(admin, "/admin/exclusions", person_a=ids["Monika B"], person_b=ids["Anurag R"])
    assert "already excluded" in r.text
    assert "no longer exists" in admin_post(admin, "/admin/exclusions", person_a=ids["Anurag R"], person_b=99999).text


def test_lock_needs_three_people(client, outbox):
    sign_in(client, outbox, ADMIN, passcode="")
    admin_post(client, "/admin/passcode", passcode=PASSCODE)
    admin_post(client, "/admin/participants", entries="A One, a@pravaig.com\nB Two, b@pravaig.com")
    r = admin_post(client, "/admin/lock")
    assert "At least 3 participants" in r.text and "Not locked" in r.text


def test_impossible_exclusions_leave_draw_unlocked(client, outbox):
    sign_in(client, outbox, ADMIN, passcode="")
    admin_post(client, "/admin/passcode", passcode=PASSCODE)
    admin_post(client, "/admin/participants", entries="A One, a@pravaig.com\nB Two, b@pravaig.com\nC Three, c@pravaig.com")
    ids = _ids(client.get("/admin").text)
    admin_post(client, "/admin/exclusions", person_a=ids["A One"], person_b=ids["B Two"])
    r = admin_post(client, "/admin/lock")
    assert "Could not find a draw" in r.text and "Not locked" in r.text


def test_list_is_frozen_after_lock(admin):
    ids = _ids(admin.get("/admin").text)
    admin_post(admin, "/admin/lock")
    assert "draw is locked" in admin_post(admin, "/admin/participants", entries="New P, newp@pravaig.com").text
    assert "draw is locked" in admin_post(admin, f"/admin/participants/{ids['Anurag R']}/delete").text
    assert "draw is locked" in admin_post(admin, "/admin/exclusions", person_a=ids["Anurag R"], person_b=ids["Monika B"]).text
    assert "already locked" in admin_post(admin, "/admin/lock").text
    assert "Players (5)" in admin.get("/admin").text


def test_reset_rules(admin, app, outbox):
    admin_post(admin, "/admin/lock")
    # Nobody has drawn yet: reset needs no confirmation.
    assert "Draw reset" in admin_post(admin, "/admin/reset", confirm="").text
    admin_post(admin, "/admin/lock")
    c = new_client(app)
    sign_in(c, outbox, DEMO[3][1])
    first = draw(c).json()["receiver"]
    assert "Type RESET" in admin_post(admin, "/admin/reset", confirm="reset please").text
    assert "Draw reset" in admin_post(admin, "/admin/reset", confirm=" reset ").text
    # After reset the player is back to waiting and their reveal is cleared.
    assert "has not opened yet" in c.get("/draw").text
    admin_post(admin, "/admin/lock")
    assert "Draw my person" in c.get("/draw").text
    assert first  # a name was shown before the reset


def test_wipe_requires_typed_confirmation(admin):
    r = admin_post(admin, "/admin/wipe", confirm="")
    assert "Type WIPE" in r.text and "Players (5)" in r.text
    admin_post(admin, "/admin/event", title="Demo", budget="Rs 1", exchange_date="x", note="y")
    admin_post(admin, "/admin/lock")
    r = admin_post(admin, "/admin/wipe", confirm="wipe")
    assert "No one added yet" in r.text and "Not locked" in r.text
    assert 'value="Rs 1"' not in r.text


def test_share_link_uses_public_url(db_url, outbox):
    from app.db import Base
    from app.main import create_app
    from tests.conftest import make_settings

    app = create_app(make_settings(db_url, public_url="santa-pravaig.vercel.app"), email_sender=outbox)
    try:
        c = new_client(app)
        sign_in(c, outbox, ADMIN, passcode="")
        admin_post(c, "/admin/passcode", passcode=PASSCODE)
        admin_post(c, "/admin/participants", entries="\n".join(f"{n}, {e}" for n, e in DEMO))
        r = admin_post(c, "/admin/lock")
        assert "https://santa-pravaig.vercel.app" in r.text
    finally:
        Base.metadata.drop_all(app.state.database.engine)


def test_admin_page_never_shows_pairs(admin, app, outbox, db):
    admin_post(admin, "/admin/lock")
    clients = [player(app, admin, email) for _name, email in DEMO]
    before = admin.get("/admin").text  # everyone signed in, nobody drawn yet
    for c in clients:
        assert draw(c).status_code == 200
    after = admin.get("/admin").text
    assert after.count(">Yes<") == 5
    # Revealing changes only the badges: no name appears more often than before.
    for name, _email in DEMO:
        assert after.count(name) == before.count(name), name


def test_service_level_wipe_then_reimport(admin, db, settings):
    services.wipe_everything(db)
    result = services.add_participants(db, settings, "\n".join(f"{n}, {e}" for n, e in DEMO))
    assert len(result.added) == 5


def test_rename_works_after_lock_and_keeps_pairs(admin, app, db):
    admin_post(admin, "/admin/participants", entries="Dawal, dvk@pravaig.com")
    admin_post(admin, "/admin/lock")
    person = services.find_participant(db, "dvk@pravaig.com")
    before = {a.giver_id: a.receiver_id for a in db.scalars(__import__("sqlalchemy").select(__import__("app.models", fromlist=["Assignment"]).Assignment))}
    r = admin_post(admin, f"/admin/participants/{person.id}/rename", name="  Dhawal   Khullar ")
    assert "Renamed to Dhawal Khullar" in r.text and ">Dhawal Khullar<" in r.text
    db.expire_all()
    after = {a.giver_id: a.receiver_id for a in db.scalars(__import__("sqlalchemy").select(__import__("app.models", fromlist=["Assignment"]).Assignment))}
    assert before == after
    assert "cannot be empty" in admin_post(admin, f"/admin/participants/{person.id}/rename", name="   ").text


def test_players_cannot_rename(admin, app, db):
    c = player(app, admin, DEMO[1][1])
    pid = services.find_participant(db, DEMO[1][1]).id
    r = c.post(f"/admin/participants/{pid}/rename", data={"name": "Hacked", "csrf": csrf_from(c.get("/draw").text)})
    assert r.status_code == 403
