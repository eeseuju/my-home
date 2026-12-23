import pytest
from sqlalchemy.exc import IntegrityError

from globee.core.db import migrate
from globee.core.models import Outbox
from globee.core.states import RunStatus
from globee.core.store import create_run, get_run, open_approval, save_decision


def test_migrate_twice_changes_nothing(session):
    assert migrate(session.connection()) == []


def test_save_and_read_run(session, install):
    run_id, created = create_run(session, install(), "매물-1")
    run = get_run(session, run_id)

    assert created
    assert run.business_key == "매물-1"
    assert run.status == RunStatus.RECEIVED
    assert run.created_at.tzinfo is not None


def test_same_work_returns_existing_run(session, install):
    installation = install()
    first, _ = create_run(session, installation, "매물-1")

    assert create_run(session, installation, "매물-1") == (first, False)


def test_retry_and_other_globe_make_new_run(session, install):
    installation = install()
    create_run(session, installation, "매물-1")

    assert create_run(session, installation, "매물-1", attempt=2)[1]
    assert create_run(session, install("KANT"), "매물-1")[1]


def test_same_notice_is_blocked(session, install):
    run_id, _ = create_run(session, install(), "매물-1")
    session.add(Outbox(run_id=run_id, kind="result", payload={}))
    session.flush()

    session.add(Outbox(run_id=run_id, kind="result", payload={}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_decision_is_saved_only_once(session, install):
    run_id, _ = create_run(session, install(), "매물-1")
    open_approval(session, run_id)

    assert (
        save_decision(session, run_id, "approved", "user-1", None, None) == "approved"
    )
    assert save_decision(session, run_id, "rejected", "user-1", None, None) is None
