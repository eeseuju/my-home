import psycopg
import pytest

from globee.core.db import migrate
from globee.core.states import RunStatus
from globee.core.store import create_run, get_run, open_approval, save_decision


def test_migrate_twice_changes_nothing(conn):
    assert migrate(conn) == []


def test_save_and_read_run(conn, install):
    run_id, created = create_run(conn, install(), "매물-1")
    run = get_run(conn, run_id)

    assert created
    assert run["business_key"] == "매물-1"
    assert run["status"] == RunStatus.RECEIVED
    assert run["created_at"].tzinfo is not None


def test_same_work_returns_existing_run(conn, install):
    installation = install()
    first, _ = create_run(conn, installation, "매물-1")

    assert create_run(conn, installation, "매물-1") == (first, False)


def test_retry_and_other_globe_make_new_run(conn, install):
    installation = install()
    create_run(conn, installation, "매물-1")

    assert create_run(conn, installation, "매물-1", attempt=2)[1]
    assert create_run(conn, install("KANT"), "매물-1")[1]


def test_same_notice_is_blocked(conn, install):
    run_id, _ = create_run(conn, install(), "매물-1")
    add = "insert into outbox (run_id, kind, payload) values (%s, 'result', '{}')"
    conn.execute(add, [run_id])

    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(add, [run_id])


def test_decision_is_saved_only_once(conn, install):
    run_id, _ = create_run(conn, install(), "매물-1")
    open_approval(conn, run_id)

    assert save_decision(conn, run_id, "approved", "user-1", None, None) == "approved"
    assert save_decision(conn, run_id, "rejected", "user-1", None, None) is None
