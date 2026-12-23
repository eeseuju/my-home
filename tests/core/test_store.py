import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from globee.core.db import migrate
from globee.core.models import Audit, Outbox
from globee.core.states import InvalidTransition, RunStatus
from globee.core.store import (
    create_run,
    get_run,
    open_approval,
    save_decision,
    set_status,
)


def test_migrate_twice_changes_nothing(session):
    assert migrate(session.connection()) == []


def test_migrate_allows_percent_sign(session, monkeypatch, tmp_path):
    folder = tmp_path / "core/sql"
    folder.mkdir(parents=True)
    sql = "-- 80% 규칙\ncreate table percent_test (id int); select 'a' like 'a%';"
    (folder / "001_percent.sql").write_text(sql, encoding="utf-8")
    monkeypatch.setattr("globee.core.db.ROOT", tmp_path)

    assert migrate(session.connection()) == ["core/sql/001_percent.sql"]


def test_wrong_current_status_is_refused(session, install):
    run_id, _ = create_run(session, install(), "매물-1")

    with pytest.raises(InvalidTransition):
        set_status(session, run_id, RunStatus.VALIDATED, RunStatus.FAILED)
    assert get_run(session, run_id).status == RunStatus.RECEIVED
    assert session.scalar(select(func.count()).select_from(Audit)) == 0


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
