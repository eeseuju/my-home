import os
from uuid import uuid4

import psycopg
import pytest

from globee.core.db import connect, migrate
from globee.core.states import RunStatus
from globee.core.store import create_run, get_run

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"), reason="DATABASE_URL이 없음"
)


@pytest.fixture
def conn():
    """임시 공간(schema)에 테이블을 만들고, 끝나면 전부 취소한다."""
    with connect() as c:
        schema = f"test_{uuid4().hex}"
        c.execute(f"create schema {schema}")
        c.execute(f"set local search_path to {schema}")
        migrate(c)
        yield c
        c.rollback()


def install(conn, name="my-home"):
    globe = conn.execute(
        "insert into workspaces (owner_user_id, name) values ('user-1', %s) returning id",
        [name],
    ).fetchone()
    return conn.execute(
        "insert into agent_installations (workspace_id, agent)"
        " values (%s, 'fake') returning id",
        [globe["id"]],
    ).fetchone()["id"]


def test_migrate_twice_changes_nothing(conn):
    assert migrate(conn) == []


def test_save_and_read_run(conn):
    run_id, created = create_run(conn, install(conn), "매물-1")
    run = get_run(conn, run_id)

    assert created
    assert run["business_key"] == "매물-1"
    assert run["status"] == RunStatus.RECEIVED
    assert run["created_at"].tzinfo is not None


def test_same_work_returns_existing_run(conn):
    installation = install(conn)
    first, _ = create_run(conn, installation, "매물-1")

    assert create_run(conn, installation, "매물-1") == (first, False)


def test_retry_and_other_globe_make_new_run(conn):
    installation = install(conn)
    create_run(conn, installation, "매물-1")

    assert create_run(conn, installation, "매물-1", attempt=2)[1]
    assert create_run(conn, install(conn, "KANT"), "매물-1")[1]


def test_same_notice_is_blocked(conn):
    run_id, _ = create_run(conn, install(conn), "매물-1")
    add = "insert into outbox (run_id, kind, payload) values (%s, 'result', '{}')"
    conn.execute(add, [run_id])

    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(add, [run_id])
