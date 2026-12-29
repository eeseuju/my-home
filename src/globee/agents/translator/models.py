"""번역 요정 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW

EMPTY = text("''")
EMPTY_LIST = text("'[]'")


class TranslatorJob(Base):
    """번역할 메일 하나. 파일이 여러 개일 수 있다."""

    __tablename__ = "translator_jobs"
    __table_args__ = (
        UniqueConstraint("installation_id", "mail_id"),
        CheckConstraint("round >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    mail_id: Mapped[str]
    files: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_LIST)
    links: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_LIST)
    status: Mapped[str]
    step: Mapped[str] = mapped_column(server_default=EMPTY)
    targets: Mapped[str] = mapped_column(server_default=EMPTY)
    round: Mapped[int] = mapped_column(server_default=text("1"))
    summary: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_LIST)
    error: Mapped[str] = mapped_column(server_default=EMPTY)
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(server_default=NOW)
