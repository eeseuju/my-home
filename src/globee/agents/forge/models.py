"""제련소 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW


class ForgeSubmission(Base):
    """접수한 글. 원문은 이 테이블에만, 암호화해서 잠깐 둔다."""

    __tablename__ = "forge_submissions"
    __table_args__ = (
        UniqueConstraint("installation_id", "input_key"),
        CheckConstraint("attempt >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    input_key: Mapped[str]  # 비밀키를 섞은 글의 지문
    key_id: Mapped[str]  # 어느 키로 잠갔는지
    raw_text_enc: Mapped[bytes | None]
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
    # 다른 글로브에서 넘겨받은 글. 다시 넘기자고 안 한다
    received: Mapped[bool] = mapped_column(server_default=text("false"))


class ForgeReport(Base):
    """정리 결과. 문장은 암호화해서 두고, 숫자만 그대로 둔다."""

    __tablename__ = "forge_reports"
    __table_args__ = (
        CheckConstraint("move_state in ('asked', 'moving', 'moved', 'stayed')"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    submission_id: Mapped[UUID] = mapped_column(
        ForeignKey("forge_submissions.id"), unique=True
    )
    key_id: Mapped[str]
    body_enc: Mapped[bytes | None]
    excuse_chars: Mapped[int]
    counted_chars: Mapped[int]
    safety_stop: Mapped[bool]
    kept: Mapped[bool] = mapped_column(server_default=text("false"))
    tags_enc: Mapped[bytes | None]
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
    delete_after: Mapped[datetime | None]
    move_target: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id"))
    move_state: Mapped[str | None]
    move_at: Mapped[datetime | None]


class ForgeTodo(Base):
    """Todoist를 연결하지 않은 글로브의 할 일."""

    __tablename__ = "forge_todos"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    marker: Mapped[str] = mapped_column(unique=True)
    title: Mapped[str]
    due_at: Mapped[datetime | None]
    done_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
