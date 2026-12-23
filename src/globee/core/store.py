"""실행을 저장하고 읽는다. SQL CRUD는 이 파일에만 둔다."""

from uuid import UUID

import psycopg

from globee.core.states import RunStatus


def create_run(
    conn: psycopg.Connection, installation_id: UUID, business_key: str, attempt: int = 1
) -> tuple[UUID, bool]:
    """(실행 ID, 새로 만들었는지). 이미 있는 일이면 기존 실행의 ID를 돌려준다."""
    key = [installation_id, business_key, attempt]
    new = conn.execute(
        "insert into runs (installation_id, business_key, attempt, status)"
        " values (%s, %s, %s, %s)"
        " on conflict (installation_id, business_key, attempt) do nothing"
        " returning id",
        [*key, RunStatus.RECEIVED],
    ).fetchone()
    if new:
        return new["id"], True

    old = conn.execute(
        "select id from runs"
        " where installation_id = %s and business_key = %s and attempt = %s",
        key,
    ).fetchone()
    return old["id"], False


def get_run(conn: psycopg.Connection, run_id: UUID) -> dict | None:
    return conn.execute("select * from runs where id = %s", [run_id]).fetchone()
