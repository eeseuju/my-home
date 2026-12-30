"""공통 테이블의 모델. sql 폴더의 파일과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base

NOW = text("now()")
NEW_ID = text("gen_random_uuid()")


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    owner_user_id: Mapped[str]  # Keycloak 사용자 ID
    name: Mapped[str]


class AgentInstallation(Base):
    __tablename__ = "agent_installations"
    __table_args__ = (UniqueConstraint("workspace_id", "agent"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    agent: Mapped[str]  # "dog"
    # 키나 토큰은 넣지 않는다
    config: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    installed_at: Mapped[datetime] = mapped_column(server_default=NOW)
    reenabled_at: Mapped[datetime | None]


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("installation_id", "business_key", "attempt"),
        CheckConstraint("attempt >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    business_key: Mapped[str]  # 무엇이 같은 일인지
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str]  # states.py의 RunStatus
    external_ids: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))
    errors: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(server_default=NOW)


class Approval(Base):
    __tablename__ = "approvals"

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    decision: Mapped[str | None]  # approved, rejected, expired. 비어 있으면 대기 중
    choice: Mapped[str | None]
    decided_by: Mapped[str | None]
    reason: Mapped[str | None]
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]


class Outbox(Base):
    __tablename__ = "outbox"
    # 같은 알림을 두 번 보내지 않는다
    __table_args__ = (UniqueConstraint("run_id", "kind"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    kind: Mapped[str]  # "approval_request", "result"
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    tries: Mapped[int] = mapped_column(server_default=text("0"))


class Audit(Base):
    __tablename__ = "audit"

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), index=True)
    at: Mapped[datetime] = mapped_column(server_default=NOW)
    node: Mapped[str | None]
    event: Mapped[str]
    from_status: Mapped[str | None]
    to_status: Mapped[str | None]
    actor: Mapped[str]
    # 비밀값과 원문은 가리고 넣는다
    detail: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'"))


class MessagePost(Base):
    __tablename__ = "message_posts"
    __table_args__ = (CheckConstraint("status in ('sending', 'sent')"),)

    marker: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"))
    status: Mapped[str]
    message_id: Mapped[str | None]  # 보낸 뒤 채운다
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class BotPrompt(Base):
    """Discord 봇이 올린 질문과 승인 카드. 같은 것을 두 번 올리거나 두 번 받지 않게 한다."""

    __tablename__ = "bot_prompts"
    __table_args__ = (CheckConstraint("status in ('open', 'closed')"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    key: Mapped[str] = mapped_column(unique=True)  # run:<id>, result:<id>, ask:<...>
    payload: Mapped[dict] = mapped_column(JSONB)  # 버튼과 글
    status: Mapped[str] = mapped_column(server_default=text("'open'"))
    posted: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class GlobeVisit(Base):
    """줄이 있으면 방문을 허용한 글로브."""

    __tablename__ = "globe_visits"

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )


class InviteCode(Base):
    """글로브의 지금 초대 코드."""

    __tablename__ = "invite_codes"

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    code: Mapped[str] = mapped_column(unique=True)
    visit_total: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))


class Visit(Base):
    """한 사람이 하루에 한 번 방문한 기록."""

    __tablename__ = "visits"

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    visitor: Mapped[str] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)


class GuestEntry(Base):
    """방명록 한 줄."""

    __tablename__ = "guestbook"
    __table_args__ = (Index(None, "workspace_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    author: Mapped[str]
    text: Mapped[str]  # 로그와 감사로그에 남기지 않는다
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class Connection(Base):
    """글로브마다 연결한 외부 서비스."""

    __tablename__ = "connections"
    __table_args__ = (
        CheckConstraint(
            "service in ('google_calendar', 'google_sheet', 'todoist', 'discord')"
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    service: Mapped[str] = mapped_column(primary_key=True)
    secret: Mapped[str]  # 암호화한 값. 로그와 응답에 남기지 않는다
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class SettingChange(Base):
    """관리자 설정의 변경 이력. 가장 새 줄이 지금 값이다."""

    __tablename__ = "setting_changes"
    __table_args__ = (Index(None, "name", "id"),)

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    name: Mapped[str]
    value: Mapped[Any] = mapped_column(JSONB)
    changed_by: Mapped[str]
    changed_at: Mapped[datetime] = mapped_column(server_default=NOW)


class LlmUsage(Base):
    """사람이 하루에 부른 AI 횟수."""

    __tablename__ = "llm_usage"

    owner_user_id: Mapped[str] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    calls: Mapped[int]


class Memo(Base):
    """웹 화면의 메모판."""

    __tablename__ = "memos"
    __table_args__ = (
        CheckConstraint("scope in ('team', 'mine')"),
        CheckConstraint("color in ('yel', 'pink', 'mint', 'sky')"),
        Index(None, "workspace_id", "scope", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    scope: Mapped[str]
    text: Mapped[str]  # 로그와 감사로그에 남기지 않는다
    color: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class AffinityEvent(Base):
    """친밀도가 오른 일 하나."""

    __tablename__ = "affinity_events"
    __table_args__ = (
        UniqueConstraint("installation_id", "dedup_key"),
        CheckConstraint("points > 0"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    reason: Mapped[str]  # 코드에 적어 둔 짧은 이름
    points: Mapped[int]
    dedup_key: Mapped[str]
    at: Mapped[datetime] = mapped_column(server_default=NOW)


class LocalEvent(Base):
    """캘린더를 연결하지 않은 글로브의 일정."""

    __tablename__ = "local_events"

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id"), primary_key=True
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str]
    description: Mapped[str] = mapped_column(server_default=text("''"))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    all_day: Mapped[bool] = mapped_column(server_default=text("false"))
    updated_by: Mapped[str | None]
    previous: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
