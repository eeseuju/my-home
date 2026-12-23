"""실행과 승인을 저장하고 읽는다. SQL CRUD는 이 파일에만 둔다."""

from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from globee.core.states import InvalidTransition, RunStatus, check_transition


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


def get_installation(conn: psycopg.Connection, installation_id: UUID) -> dict | None:
    return conn.execute(
        "select * from agent_installations where id = %s", [installation_id]
    ).fetchone()


def set_status(
    conn: psycopg.Connection,
    run_id: UUID,
    now: RunStatus,
    new: RunStatus,
    actor: str = "core",
    error: str | None = None,
) -> None:
    """지금 상태가 now일 때만 new로 바꾸고, 감사로그를 함께 남긴다."""
    check_transition(now, new)
    changed = conn.execute(
        "update runs set status = %s, errors = errors || %s, updated_at = now()"
        " where id = %s and status = %s",
        [new, Jsonb([error] if error else []), run_id, now],
    ).rowcount
    if not changed:
        raise InvalidTransition(f"{now} 상태가 아닙니다")
    conn.execute(
        "insert into audit (run_id, event, from_status, to_status, actor)"
        " values (%s, 'status', %s, %s, %s)",
        [run_id, now, new, actor],
    )


def save_external_id(
    conn: psycopg.Connection, run_id: UUID, key: str, external_id: str
) -> None:
    conn.execute(
        "update runs set external_ids = external_ids || %s, updated_at = now()"
        " where id = %s",
        [Jsonb({key: external_id}), run_id],
    )


def open_approval(conn: psycopg.Connection, run_id: UUID) -> None:
    conn.execute(
        "insert into approvals (run_id, expires_at)"
        " values (%s, now() + interval '24 hours')",
        [run_id],
    )


def save_decision(
    conn: psycopg.Connection,
    run_id: UUID,
    decision: str,
    by: str,
    choice: str | None,
    reason: str | None,
) -> str | None:
    """저장된 결정을 돌려준다. 24시간이 지났으면 expired, 이미 결정됐으면 None."""
    row = conn.execute(
        "update approvals set"
        " decision = case when expires_at <= now() then 'expired' else %s end,"
        " decided_by = %s, choice = %s, reason = %s, decided_at = now()"
        " where run_id = %s and decision is null"
        " returning decision",
        [decision, by, choice, reason, run_id],
    ).fetchone()
    return row["decision"] if row else None


def list_globes(conn: psycopg.Connection, owner: str) -> list[dict]:
    return conn.execute(
        "select id, name from workspaces where owner_user_id = %s order by name",
        [owner],
    ).fetchall()


def get_globe(conn: psycopg.Connection, workspace_id: UUID) -> dict | None:
    return conn.execute(
        "select * from workspaces where id = %s", [workspace_id]
    ).fetchone()


def find_installation(
    conn: psycopg.Connection, workspace_id: UUID, agent: str
) -> dict | None:
    return conn.execute(
        "select * from agent_installations where workspace_id = %s and agent = %s",
        [workspace_id, agent],
    ).fetchone()


def list_runs(
    conn: psycopg.Connection, workspace_id: UUID, status: RunStatus | None
) -> list[dict]:
    """최근 실행 50개."""
    return conn.execute(
        "select r.id as run_id, i.agent, r.status, r.created_at from runs r"
        " join agent_installations i on i.id = r.installation_id"
        " where i.workspace_id = %s and (%s::text is null or r.status = %s)"
        " order by r.created_at desc limit 50",
        [workspace_id, status, status],
    ).fetchall()
