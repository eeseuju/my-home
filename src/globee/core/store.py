"""실행과 승인을 저장하고 읽는다. core 테이블의 읽기·쓰기는 이 파일에만 둔다."""

import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ScalarSelect,
    case,
    delete,
    exists,
    func,
    or_,
    select,
    type_coerce,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session, aliased

from globee.core.affinity import SNACK
from globee.core.models import (
    AffinityEvent,
    AgentInstallation,
    Approval,
    Audit,
    BotPrompt,
    GlobeVisit,
    GuestEntry,
    InviteCode,
    Memo,
    Outbox,
    Run,
    Visit,
    Workspace,
)
from globee.core.states import (
    NEXT,
    InvalidTransition,
    RunStatus,
    check_transition,
)

APPROVAL_TTL = timedelta(hours=24)
# 끝나면 알리는 상태. 사용자가 직접 누른 REJECTED는 뺀다. SKIPPED는 이유가 있을 때만
NOTIFY_RESULT = {
    RunStatus.SUCCEEDED,
    RunStatus.FAILED,
    RunStatus.EXPIRED,
    RunStatus.COMPENSATED,
    RunStatus.MANUAL_REQUIRED,
}

# 화면의 추억 물건이 생기는 함께한 횟수
MILESTONES = (1, 5)


def _jsonb(value: dict | list):
    """jsonb 열에 `||`로 이어 붙일 값."""
    return type_coerce(value, JSONB)


def set_lock_timeout(session: Session, timeout: str) -> None:
    """이 트랜잭션에서만 잠긴 줄을 기다리는 시간을 정한다(set local과 같다)."""
    session.execute(select(func.set_config("lock_timeout", timeout, True)))


def create_run(
    session: Session, installation_id: UUID, business_key: str, attempt: int = 1
) -> tuple[UUID, bool]:
    """(실행 ID, 새로 만들었는지). 이미 있는 일이면 기존 실행의 ID를 돌려준다."""
    key = {
        "installation_id": installation_id,
        "business_key": business_key,
        "attempt": attempt,
    }
    new = session.scalar(
        insert(Run)
        .values(**key, status=RunStatus.RECEIVED)
        .on_conflict_do_nothing(index_elements=list(key))
        .returning(Run.id)
    )
    if new:
        return new, True

    return session.scalars(select(Run.id).filter_by(**key)).one(), False


def get_run(session: Session, run_id: UUID) -> Run | None:
    # 이 세션이 앞서 읽어 둔 값이 아니라 지금 DB에 있는 값을 읽는다
    return session.get(Run, run_id, populate_existing=True)


def waiting_runs(session: Session, installation_id: UUID) -> list[UUID]:
    """승인을 기다리는 실행."""
    return list(
        session.scalars(
            select(Run.id)
            .where(
                Run.installation_id == installation_id,
                Run.status == RunStatus.WAITING_APPROVAL,
            )
            .order_by(Run.created_at)
        )
    )


def latest_runs(
    session: Session, installation_id: UUID, keys: list[str]
) -> dict[str, Run]:
    """업무 키마다 마지막 시도. 아직 실행한 적이 없는 키는 빠진다."""
    rows = session.scalars(
        select(Run)
        .where(Run.installation_id == installation_id, Run.business_key.in_(keys))
        .order_by(Run.attempt)
        .execution_options(populate_existing=True)
    )
    return {run.business_key: run for run in rows}


def find_latest_run(
    session: Session, installation_id: UUID, business_key: str
) -> Run | None:
    """같은 일의 실행 중 attempt가 가장 큰 것."""
    return session.scalar(
        select(Run)
        .filter_by(installation_id=installation_id, business_key=business_key)
        .order_by(Run.attempt.desc())
        .limit(1)
    )


def get_installation(
    session: Session, installation_id: UUID, lock: bool = False
) -> AgentInstallation | None:
    """lock을 주면 이 세션이 끝날 때까지 다른 곳에서 고치지 못한다."""
    return session.get(
        AgentInstallation,
        installation_id,
        populate_existing=True,
        with_for_update=lock or None,
    )


def set_status(
    session: Session,
    run_id: UUID,
    now: RunStatus,
    new: RunStatus,
    actor: str = "core",
    error: str | None = None,
    idle: timedelta | None = None,
    skip_reason: str = "",
    node: str | None = None,
) -> None:
    """지금 상태가 now일 때만 new로 바꾸고, 감사로그와 알림을 함께 남긴다.

    idle을 주면 마지막 변경이 그보다 오래됐을 때만 바꾼다.
    """
    check_transition(now, new)
    query = update(Run).where(Run.id == run_id, Run.status == now)
    if idle is not None:
        query = query.where(Run.updated_at < func.now() - idle)
    changed = session.scalar(
        query.values(
            status=new,
            errors=Run.errors.op("||")(_jsonb([error] if error else [])),
            updated_at=func.now(),
        )
        .returning(Run.id)
        .execution_options(synchronize_session=False)
    )
    if not changed:
        raise InvalidTransition(f"{now} 상태가 아닙니다")
    session.add(
        Audit(
            run_id=run_id,
            event="status",
            from_status=now,
            to_status=new,
            actor=actor,
            node=node,
        )
    )
    session.flush()
    _add_notice(session, run_id, new, skip_reason)


def _add_notice(
    session: Session, run_id: UUID, status: RunStatus, skip_reason: str
) -> None:
    """알릴 상태면 outbox에 넣는다. 같은 (run_id, kind)가 있으면 넘어간다."""
    payload: dict[str, str] = {"status": status}
    if status == RunStatus.WAITING_APPROVAL:
        kind = "approval_request"
    elif status == RunStatus.SKIPPED and skip_reason:
        kind, payload["skip_reason"] = "result", skip_reason
    elif status in NOTIFY_RESULT:
        kind = "result"
    else:
        return
    session.execute(
        insert(Outbox)
        .values(run_id=run_id, kind=kind, payload=payload)
        .on_conflict_do_nothing(index_elements=["run_id", "kind"])
    )


# 이 시간 넘게 봇이 조용하면 웹훅으로도 알린다
BOT_SILENCE = timedelta(minutes=3)


def find_pending_notices(session: Session) -> list[tuple[UUID, int]]:
    """(알림 ID, 지금까지 실패한 횟수)."""
    rows = session.execute(
        select(Outbox.id, Outbox.tries).where(Outbox.status == "pending")
    )
    return [(notice_id, tries) for notice_id, tries in rows]


def claim_notice(session: Session, notice_id: UUID, tries: int) -> Outbox | None:
    """트랜잭션이 끝날 때까지 잠근다. 남이 잡았거나 그 사이 바뀌었으면 None."""
    return session.scalar(
        select(Outbox)
        .where(
            Outbox.id == notice_id, Outbox.status == "pending", Outbox.tries == tries
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )


def get_notice_target(
    session: Session, run_id: UUID
) -> tuple[str, str, dict, bool, UUID]:
    """(실행 상태, 에이전트 이름, 설치 설정, 켜져 있는지, 글로브 ID)."""
    status, agent, config, enabled, workspace_id = session.execute(
        select(
            Run.status,
            AgentInstallation.agent,
            AgentInstallation.config,
            AgentInstallation.enabled,
            AgentInstallation.workspace_id,
        )
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(Run.id == run_id)
    ).one()
    return status, agent, config, enabled, workspace_id


def has_unfinished_run(session: Session, installation_id: UUID) -> bool:
    query = select(Run.id).where(
        Run.installation_id == installation_id, Run.status.in_(list(NEXT))
    )
    return session.scalar(query.limit(1)) is not None


def blank_bot_prompts(session: Session, installation_id: UUID) -> None:
    """봇 카드의 글을 비우고 닫는다. 줄은 남겨 같은 카드를 다시 올리지 않는다."""
    rows = session.scalars(
        select(BotPrompt).where(
            BotPrompt.installation_id == installation_id,
            ~BotPrompt.key.startswith("alive:"),  # 봇이 켜져 있다는 표시
        )
    )
    for row in rows:
        kept = {
            name: value
            for name, value in row.payload.items()
            if name in ("run_id", "message", "channel")
        }
        row.payload = {**kept, "title": "", "lines": [], "buttons": []}
        row.status = "closed"


def has_bot_card(session: Session, run_id: UUID) -> bool:
    """봇이 이 실행의 카드를 만들었는지. 키 모양은 desk.py와 같아야 한다."""
    key = f"run:{run_id}"
    return session.scalar(select(BotPrompt.id).filter_by(key=key)) is not None


def beat_bot(session: Session, workspace_id: UUID) -> None:
    """봇이 살아 있다고 적는다. 새 표를 만들지 않고 bot_prompts의 닫힌 한 줄을 쓴다."""
    installation = session.scalar(
        select(AgentInstallation.id)
        .filter_by(workspace_id=workspace_id)
        .order_by(AgentInstallation.id)
        .limit(1)
    )
    if installation is None:
        return
    payload = {"at": datetime.now(UTC).isoformat()}
    session.execute(
        insert(BotPrompt)
        .values(
            installation_id=installation,
            key=f"alive:{workspace_id}",
            payload=payload,
            status="closed",
            posted=True,
        )
        .on_conflict_do_update(index_elements=["key"], set_={"payload": payload})
    )


def bot_alive(session: Session, workspace_id: UUID) -> bool:
    payload = session.scalar(
        select(BotPrompt.payload).filter_by(key=f"alive:{workspace_id}")
    )
    if payload is None:
        return False
    return datetime.now(UTC) - datetime.fromisoformat(payload["at"]) < BOT_SILENCE


def record_notice_failure(
    session: Session, run_id: UUID, kind: str, error: str
) -> None:
    detail = {"kind": kind, "error": error}
    session.add(
        Audit(run_id=run_id, event="notify_failed", actor="core", detail=detail)
    )


def save_external_id(
    session: Session, run_id: UUID, key: str, external_id: str
) -> None:
    session.execute(
        update(Run)
        .where(Run.id == run_id)
        .values(
            external_ids=Run.external_ids.op("||")(_jsonb({key: external_id})),
            updated_at=func.now(),
        )
        .execution_options(synchronize_session=False)
    )


def find_idle_runs(
    session: Session, statuses: list[RunStatus], idle: timedelta
) -> list[tuple[UUID, str]]:
    """(실행 ID, 상태). 마지막 변경이 idle보다 오래된 것."""
    rows = session.execute(
        select(Run.id, Run.status).where(
            Run.status.in_(statuses), Run.updated_at < func.now() - idle
        )
    )
    return [(run_id, status) for run_id, status in rows]


def find_old_checkpoints(
    session: Session,
    statuses: list[RunStatus],
    age: timedelta | None,
    installation_id: UUID | None = None,
    business_key: str | None = None,
) -> list[tuple[UUID, str]]:
    """(실행 ID, 에이전트). 끝난 지 age가 지났고 멈춘 지점을 아직 지우지 않은 것.

    age가 없으면 방금 끝난 것도 고른다. 나머지 두 값을 주면 그 설치, 그 일만 본다.
    """
    deleted = select(Audit.id).where(
        Audit.run_id == Run.id, Audit.event == "checkpoint_deleted"
    )
    query = (
        select(Run.id, AgentInstallation.agent)
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(Run.status.in_(statuses), ~deleted.exists())
    )
    if age is not None:  # 끝난 뒤에는 updated_at이 바뀌지 않는다
        query = query.where(Run.updated_at < func.now() - age)
    if installation_id is not None:
        query = query.where(Run.installation_id == installation_id)
    if business_key is not None:
        query = query.where(Run.business_key == business_key)
    rows = session.execute(query)
    return [(run_id, agent) for run_id, agent in rows]


def record_undo(session: Session, run_id: UUID, detail: dict) -> None:
    """되돌린 결과를 남긴다. 되돌리는 중인 실행이 멈춘 것으로 보이지 않게 시각도 바꾼다."""
    session.add(Audit(run_id=run_id, event="undo", actor="core", detail=detail))
    session.execute(
        update(Run)
        .where(Run.id == run_id, Run.status == RunStatus.COMPENSATING)
        .values(updated_at=func.now())
        .execution_options(synchronize_session=False)
    )
    session.flush()


def record_tool(
    session: Session, run_id: UUID, detail: dict, event: str = "tool"
) -> None:
    """외부 도구를 부른 결과를 남긴다. tool은 한 번, lookup은 도구별로 모은 것이다."""
    detail = dict(detail)
    node = detail.pop("node", None)
    session.add(
        Audit(run_id=run_id, event=event, actor="core", node=node, detail=detail)
    )
    session.flush()


def open_approval(session: Session, run_id: UUID) -> None:
    session.add(Approval(run_id=run_id, expires_at=func.now() + APPROVAL_TTL))
    session.flush()


def save_decision(
    session: Session,
    run_id: UUID,
    decision: str,
    by: str,
    choice: str | None,
    reason: str | None,
) -> str | None:
    """저장된 결정을 돌려준다. 24시간이 지났으면 expired, 이미 결정됐으면 None."""
    not_expired = Approval.expires_at > func.now()
    return session.scalar(
        update(Approval)
        .where(Approval.run_id == run_id, Approval.decision.is_(None))
        .values(
            decision=case((not_expired, decision), else_="expired"),
            decided_by=case((not_expired, by), else_="core"),
            choice=case((not_expired, choice), else_=None),
            reason=case((not_expired, reason), else_=None),
            decided_at=func.now(),
        )
        .returning(Approval.decision)
        .execution_options(synchronize_session=False)
    )


def find_expired_approvals(session: Session) -> list[UUID]:
    """24시간이 지나도록 결정이 없거나, 에이전트가 꺼진 실행의 ID."""
    return list(
        session.scalars(
            select(Run.id)
            .join(Approval, Approval.run_id == Run.id)
            .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
            .where(
                Run.status == RunStatus.WAITING_APPROVAL,
                Approval.decision.is_(None),
                or_(
                    Approval.expires_at <= func.now(),
                    AgentInstallation.enabled.is_(False),
                ),
            )
        )
    )


def find_enabled_installations(
    session: Session, agent: str, enabled: bool = True
) -> list[UUID]:
    """enabled=False면 꺼진 설치."""
    return list(
        session.scalars(
            select(AgentInstallation.id).filter_by(agent=agent, enabled=enabled)
        )
    )


def list_globes(session: Session, owner: str) -> list[dict]:
    rows = session.execute(
        select(Workspace.id, Workspace.name)
        .where(Workspace.owner_user_id == owner)
        .order_by(Workspace.name)
    )
    return [dict(row) for row in rows.mappings()]


def list_all_globes(session: Session) -> list[dict]:
    """관리자용. 글로브 이름과 설정은 사용자가 쓴 글이라 읽지 않는다."""
    rows = session.execute(
        select(
            Workspace.id,
            Workspace.owner_user_id,
            AgentInstallation.agent,
            AgentInstallation.enabled,
            AgentInstallation.installed_at,
        )
        .outerjoin(AgentInstallation, AgentInstallation.workspace_id == Workspace.id)
        .order_by(Workspace.owner_user_id, Workspace.id, AgentInstallation.agent)
    )
    globes: dict[UUID, dict] = {}
    for globe, owner, agent, enabled, at in rows:
        found = globes.setdefault(
            globe,
            {"id": globe, "owner": owner, "first_installed_at": None, "agents": []},
        )
        if agent is not None:
            found["agents"].append({"name": agent, "enabled": enabled})
            # 글로브를 만든 시각은 저장하지 않아, 처음 요정을 깐 때로 대신한다
            first = found["first_installed_at"]
            found["first_installed_at"] = min(first or at, at)
    return list(globes.values())


def count_runs_by_status(session: Session) -> dict[str, int]:
    rows = session.execute(select(Run.status, func.count()).group_by(Run.status))
    return {status: count for status, count in rows}


def list_failed_runs(session: Session) -> list[dict]:
    """관리자용. 모든 글로브의 실패와 직접 확인 실행 최근 50개. 오류는 종류만 저장돼 있다."""
    rows = session.execute(
        select(
            Run.id,
            AgentInstallation.workspace_id,
            AgentInstallation.agent,
            Run.created_at,
            Run.status,
            Run.errors,
        )
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(Run.status.in_([RunStatus.FAILED, RunStatus.MANUAL_REQUIRED]))
        .order_by(Run.created_at.desc())
        .limit(50)
    )
    return [
        {
            "run_id": run_id,
            "workspace_id": workspace_id,
            "agent": agent,
            "at": at,
            "status": status,
            "error": errors[-1] if errors else None,
        }
        for run_id, workspace_id, agent, at, status, errors in rows
    ]


def find_bot_globe(
    session: Session, owner: str, agents: tuple[str, ...]
) -> UUID | None:
    """봇이 맡는 글로브. agents가 가장 많이 설치된 것, 같으면 ID가 앞선 것. 읽기만 한다.

    글로브 ID는 무작위(gen_random_uuid)라 앞선 ID가 먼저 만든 것이 아니다.
    """
    # shortcut: 모두 설치된 글로브가 둘 이상이면 ID로 고른다. 봇 A단계에서 글로브를 정한다
    return session.scalar(
        select(Workspace.id)
        .outerjoin(
            AgentInstallation,
            (AgentInstallation.workspace_id == Workspace.id)
            & AgentInstallation.agent.in_(agents),
        )
        .where(Workspace.owner_user_id == owner)
        .group_by(Workspace.id)
        .order_by(func.count(AgentInstallation.id).desc(), Workspace.id)
        .limit(1)
    )


def create_globe(session: Session, owner: str, name: str) -> UUID:
    globe = Workspace(owner_user_id=owner, name=name)
    session.add(globe)
    session.flush()
    return globe.id


def create_first_globe(session: Session, owner: str, agents: tuple[str, ...]) -> None:
    """글로브가 하나도 없는 계정에 하나 만들고 요정을 설치한다."""
    # 같은 계정의 동시 요청은 여기서 줄을 선다. 트랜잭션이 끝나면 풀린다
    session.execute(select(func.pg_advisory_xact_lock(func.hashtext(owner))))
    if list_globes(session, owner):
        return
    globe = create_globe(session, owner, "내 글로브")
    for agent in agents:
        add_installation(session, globe, agent, {})


def add_installation(
    session: Session, workspace_id: UUID, agent: str, config: dict
) -> None:
    """이미 설치돼 있으면 그대로 둔다."""
    session.execute(
        insert(AgentInstallation)
        .values(workspace_id=workspace_id, agent=agent, config=config)
        .on_conflict_do_nothing(index_elements=["workspace_id", "agent"])
    )


def count_records(session: Session, workspace_id: UUID) -> dict[str, int]:
    """이 글로브의 실행과, 그 실행에 딸린 줄의 수."""
    mine = (
        select(Run.id)
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(AgentInstallation.workspace_id == workspace_id)
    )
    columns = {
        "runs": Run.id,
        "approvals": Approval.run_id,
        "outbox": Outbox.run_id,
        "audit": Audit.run_id,
    }
    return {
        name: session.scalar(
            select(func.count()).select_from(column.class_).where(column.in_(mine))
        )
        or 0
        for name, column in columns.items()
    }


def list_memos(session: Session, workspace_id: UUID, scope: str) -> list[Memo]:
    """최신순."""
    found = session.scalars(
        select(Memo)
        .where(Memo.workspace_id == workspace_id, Memo.scope == scope)
        .order_by(Memo.created_at.desc(), Memo.id)
    )
    return list(found)


def add_memo(
    session: Session,
    workspace_id: UUID,
    scope: str,
    text: str,
    color: str,
    limit: int,
) -> Memo | None:
    """limit개가 이미 있으면 None."""
    # 동시에 붙여도 상한을 넘지 않게 글로브 줄을 잠그고 센다
    session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    if len(list_memos(session, workspace_id, scope)) >= limit:
        return None
    memo = Memo(workspace_id=workspace_id, scope=scope, text=text, color=color)
    session.add(memo)
    session.flush()
    return memo


def delete_memo(session: Session, workspace_id: UUID, memo_id: UUID) -> bool:
    """이 글로브의 메모만 지운다."""
    memo = session.get(Memo, memo_id)
    if memo is None or memo.workspace_id != workspace_id:
        return False
    session.delete(memo)
    session.flush()
    return True


def is_visitable(session: Session, workspace_id: UUID) -> bool:
    return session.get(GlobeVisit, workspace_id, populate_existing=True) is not None


def set_visitable(session: Session, workspace_id: UUID, visitable: bool) -> None:
    if visitable:
        session.execute(
            insert(GlobeVisit)
            .values(workspace_id=workspace_id)
            .on_conflict_do_nothing()
        )
    else:
        session.execute(delete(GlobeVisit).filter_by(workspace_id=workspace_id))


# 헷갈리는 글자(0 O 1 I L)는 뺀다
INVITE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def get_invite(session: Session, workspace_id: UUID) -> str | None:
    return session.scalar(
        select(InviteCode.code).where(InviteCode.workspace_id == workspace_id)
    )


def reset_invite(session: Session, workspace_id: UUID) -> str:
    """새 코드를 만든다. 옛 코드는 바로 못 쓴다."""
    code = "".join(secrets.choice(INVITE_LETTERS) for _ in range(8))
    session.execute(
        insert(InviteCode)
        .values(workspace_id=workspace_id, code=code)
        .on_conflict_do_update(index_elements=["workspace_id"], set_={"code": code})
    )
    return code


def invited_globe(session: Session, code: str) -> UUID | None:
    return session.scalar(
        select(InviteCode.workspace_id).where(InviteCode.code == code.upper())
    )


def _today():
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def add_visit(session: Session, workspace_id: UUID, visitor: str) -> None:
    """같은 사람은 하루 한 번만 센다."""
    added = session.scalar(
        insert(Visit)
        .values(workspace_id=workspace_id, visitor=visitor, day=_today())
        .on_conflict_do_nothing()
        .returning(Visit.day)
    )
    if added:
        session.execute(
            update(InviteCode)
            .where(InviteCode.workspace_id == workspace_id)
            .values(visit_total=InviteCode.visit_total + 1)
        )


def count_visits(session: Session, workspace_id: UUID) -> dict[str, int]:
    total = session.scalar(
        select(InviteCode.visit_total).where(InviteCode.workspace_id == workspace_id)
    )
    today = session.scalar(
        select(func.count()).where(
            Visit.workspace_id == workspace_id, Visit.day == _today()
        )
    )
    return {"total": total or 0, "today": today or 0}


def delete_old_visits(session: Session) -> None:
    """방문자 ID는 90일만 둔다. 총 수는 invite_codes에 남는다."""
    session.execute(delete(Visit).where(Visit.day < _today() - timedelta(days=90)))


def add_guest_entry(
    session: Session,
    workspace_id: UUID,
    author: str,
    text: str,
    total_limit: int,
    author_limit: int,
) -> UUID | None:
    """글로브 전체나 한 사람의 상한에 닿았으면 None."""
    # 동시에 남겨도 상한을 넘지 않게 글로브 줄을 잠그고 센다
    session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    total, mine = session.execute(
        select(func.count(), func.count().filter(GuestEntry.author == author)).where(
            GuestEntry.workspace_id == workspace_id
        )
    ).one()
    if total >= total_limit or mine >= author_limit:
        return None
    entry = GuestEntry(workspace_id=workspace_id, author=author, text=text)
    session.add(entry)
    session.flush()
    return entry.id


def list_guest_entries(session: Session, workspace_id: UUID) -> list[dict]:
    """최신순."""
    rows = session.execute(
        select(
            GuestEntry.id,
            GuestEntry.author,
            GuestEntry.text,
            GuestEntry.created_at.label("at"),
        )
        .where(GuestEntry.workspace_id == workspace_id)
        .order_by(GuestEntry.created_at.desc(), GuestEntry.id)
    )
    return [dict(row) for row in rows.mappings()]


def delete_guest_entry(session: Session, workspace_id: UUID, entry_id: UUID) -> bool:
    """이 글로브의 글만 지운다."""
    found = session.scalar(
        delete(GuestEntry)
        .filter_by(id=entry_id, workspace_id=workspace_id)
        .returning(GuestEntry.id)
    )
    return found is not None


def get_globe(session: Session, workspace_id: UUID) -> Workspace | None:
    return session.get(Workspace, workspace_id, populate_existing=True)


def find_installation(
    session: Session, workspace_id: UUID, agent: str
) -> AgentInstallation | None:
    return session.scalar(
        select(AgentInstallation).filter_by(workspace_id=workspace_id, agent=agent)
    )


def find_handoff_targets(
    session: Session, installation_id: UUID
) -> list[tuple[UUID, str, UUID]]:
    """(글로브 번호, 글로브 이름, 설치 번호). 같은 주인의 다른 글로브 중 같은 에이전트가 켜진 곳."""
    mine = session.execute(
        select(Workspace.id, Workspace.owner_user_id, AgentInstallation.agent)
        .join(AgentInstallation, AgentInstallation.workspace_id == Workspace.id)
        .where(AgentInstallation.id == installation_id)
    ).one()
    rows = session.execute(
        select(Workspace.id, Workspace.name, AgentInstallation.id)
        .join(AgentInstallation, AgentInstallation.workspace_id == Workspace.id)
        .where(
            Workspace.owner_user_id == mine.owner_user_id,
            Workspace.id != mine.id,
            AgentInstallation.agent == mine.agent,
            AgentInstallation.enabled,
        )
        .order_by(Workspace.name, Workspace.id)
    )
    return [(globe, name, installation) for globe, name, installation in rows]


def add_affinity(
    session: Session, installation_id: UUID, reason: str, key: str, points: int
) -> None:
    """같은 key가 이미 있으면 아무것도 하지 않는다."""
    # 일로 오르는 것도 간식과 같은 잠금을 잡는다. 안 그러면 간식이 가득 찬 점수에 쓰인다
    mine = select(AgentInstallation.workspace_id).filter_by(id=installation_id)
    lock_globe(session, mine.scalar_subquery())
    session.execute(
        insert(AffinityEvent)
        .values(
            installation_id=installation_id,
            reason=reason,
            dedup_key=key,
            points=points,
        )
        .on_conflict_do_nothing(index_elements=["installation_id", "dedup_key"])
    )


def list_affinity(session: Session, installation_id: UUID) -> list[tuple]:
    """(시각, 점수)를 오래된 것부터."""
    rows = session.execute(
        select(AffinityEvent.at, AffinityEvent.points)
        .where(AffinityEvent.installation_id == installation_id)
        .order_by(AffinityEvent.at, AffinityEvent.id)
    )
    return [tuple(row) for row in rows]


def count_together(session: Session, installation_id: UUID) -> int:
    """함께한 횟수. 간식을 준 것은 세지 않는다."""
    return session.execute(
        select(func.count())
        .select_from(AffinityEvent)
        .where(
            AffinityEvent.installation_id == installation_id,
            AffinityEvent.reason != SNACK,
        )
    ).scalar_one()


def count_snacks(session: Session, workspace_id: UUID) -> int:
    """남은 간식. 친밀도 기록 하나(간식을 준 것은 빼고)가 간식 하나라서 따로 안 적는다."""
    earned, given = session.execute(
        select(
            func.count().filter(AffinityEvent.reason != SNACK),
            func.count().filter(AffinityEvent.reason == SNACK),
        )
        .join(AgentInstallation, AgentInstallation.id == AffinityEvent.installation_id)
        .where(AgentInstallation.workspace_id == workspace_id)
    ).one()
    return earned - given


def lock_globe(session: Session, workspace_id: UUID | ScalarSelect) -> None:
    """트랜잭션이 끝날 때까지 글로브 줄을 잠근다. 잠그는 순서는 글로브 다음에 친밀도다.

    FOR NO KEY UPDATE라서, 이 글로브를 가리키는 줄(설치, 메모)을 넣는 쪽은 안 막는다.
    """
    session.execute(
        select(Workspace.id)
        .where(Workspace.id == workspace_id)
        .with_for_update(key_share=True)
    )


def give_snack(
    session: Session, workspace_id: UUID, installation_id: UUID, points: int
) -> bool:
    """간식 하나를 쓴다. 없으면 False."""
    # 동시에 눌러도 마이너스가 안 되게 글로브 줄을 잠그고 센다
    lock_globe(session, workspace_id)
    if count_snacks(session, workspace_id) < 1:
        return False
    add_affinity(session, installation_id, SNACK, f"{SNACK}:{uuid4()}", points)
    return True


def list_installations(session: Session, workspace_id: UUID) -> list[AgentInstallation]:
    return list(
        session.scalars(
            select(AgentInstallation)
            .filter_by(workspace_id=workspace_id)
            .order_by(AgentInstallation.agent)
        )
    )


def list_audit(session: Session, run_id: UUID) -> list[dict]:
    """실행에서 일어난 일을 순서대로."""
    rows = session.execute(
        select(
            Audit.at,
            Audit.event,
            Audit.from_status,
            Audit.to_status,
            Audit.actor,
            Audit.node,
            Audit.detail,
        )
        .where(Audit.run_id == run_id)
        .order_by(Audit.id)
    )
    return [dict(row) for row in rows.mappings()]


def list_unresolved_runs(session: Session, workspace_id: UUID) -> list[dict]:
    """실패한 채 남은 실행. 같은 일을 다시 실행했으면 옛 것은 뺀다. 최근 50개."""
    later = aliased(Run)
    query = (
        select(
            Run.id.label("run_id"), AgentInstallation.agent, Run.status, Run.created_at
        )
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(
            AgentInstallation.workspace_id == workspace_id,
            Run.status.in_(
                [RunStatus.FAILED, RunStatus.COMPENSATED, RunStatus.MANUAL_REQUIRED]
            ),
            ~exists().where(
                later.installation_id == Run.installation_id,
                later.business_key == Run.business_key,
                later.attempt > Run.attempt,
            ),
        )
        .order_by(Run.created_at.desc())
        .limit(50)
    )
    return [dict(row) for row in session.execute(query).mappings()]


def list_runs(
    session: Session,
    workspace_id: UUID,
    status: RunStatus | None = None,
    agent: str | None = None,
    offset: int = 0,
) -> list[dict]:
    """최근 것부터 50개. offset만큼 건너뛴다. error는 마지막 오류의 종류."""
    query = (
        select(
            Run.id.label("run_id"),
            AgentInstallation.agent,
            Run.status,
            Run.created_at,
            Run.errors,
        )
        .join(AgentInstallation, AgentInstallation.id == Run.installation_id)
        .where(AgentInstallation.workspace_id == workspace_id)
        .order_by(Run.created_at.desc(), Run.id)  # 같은 시각이어도 순서가 같게
        .offset(offset)
        .limit(50)
    )
    if status is not None:
        query = query.where(Run.status == status)
    if agent is not None:
        query = query.where(AgentInstallation.agent == agent)
    found = []
    for row in session.execute(query).mappings():
        run = dict(row)
        errors = run.pop("errors")
        found.append({**run, "error": errors[-1] if errors else None})
    return found


def list_milestones(session: Session, workspace_id: UUID) -> list[dict]:
    """요정마다 함께한 횟수가 1번, 5번이 된 때. 간식은 세지 않는다."""
    rows = session.execute(
        select(AgentInstallation.agent, AffinityEvent.at)
        .join(AgentInstallation, AgentInstallation.id == AffinityEvent.installation_id)
        .where(
            AgentInstallation.workspace_id == workspace_id,
            AffinityEvent.reason != SNACK,
        )
        .order_by(AffinityEvent.at, AffinityEvent.id)
    )
    done: Counter[str] = Counter()
    reached = []
    for agent, at in rows:
        done[agent] += 1
        if done[agent] in MILESTONES:
            reached.append({"agent": agent, "need": done[agent], "at": at})
    return reached
