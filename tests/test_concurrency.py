"""Simultaneous requests: many people drawing at once, double clicks on Lock."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from app import services


def _load(db, settings, n: int) -> None:
    services.set_passcode(db, "jingle 2026")
    services.add_participants(db, settings, "\n".join(f"P {i}, p{i}@pravaig.com" for i in range(n)))


def test_parallel_reveals_are_consistent(app, db, settings):
    _load(db, settings, 40)
    services.lock_and_generate(db)
    emails = [f"p{i}@pravaig.com" for i in range(40)] * 3  # every person clicks three times at once

    def reveal(email: str) -> tuple[str, str]:
        session = app.state.database.session_factory()
        try:
            person = services.find_participant(session, email)
            return person.name, services.reveal(session, person).name
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reveal, emails))

    seen: dict[str, str] = {}
    for giver, receiver in results:
        assert giver != receiver
        assert seen.setdefault(giver, receiver) == receiver, "same person got two different names"
    assert len(seen) == 40 and len(set(seen.values())) == 40
    assert services.draw_status(db).revealed == 40


def test_double_lock_click_generates_once(app, db, settings):
    _load(db, settings, 30)

    def lock() -> str:
        session = app.state.database.session_factory()
        try:
            services.lock_and_generate(session)
            return "ok"
        except services.ServiceError as exc:
            return str(exc)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(lambda _: lock(), range(6)))

    assert outcomes.count("ok") == 1, outcomes
    assert all(o == "ok" or "already locked" in o or "locked" in o for o in outcomes)
    from sqlalchemy import func, select

    from app.models import Assignment

    assert db.scalar(select(func.count()).select_from(Assignment)) == 30


def test_parallel_imports_do_not_duplicate(app, db, settings):
    text = "\n".join(f"Q {i}, q{i}@pravaig.com" for i in range(20))

    def load() -> int:
        session = app.state.database.session_factory()
        try:
            return len(services.add_participants(session, settings, text).added)
        except services.ServiceError:
            return 0
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        added = list(pool.map(lambda _: load(), range(4)))
    assert sum(added) == 20
    assert services.draw_status(db).total == 20
