"""캘린더 요정 테이블의 모델. sql 폴더의 .sql과 같아야 한다."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW


class CalendarRequest(Base):
    __tablename__ = "calendar_requests"
    __table_args__ = (
        UniqueConstraint("installation_id", "request_key"),
        CheckConstraint("kind in ('create', 'update', 'cancel', 'text')"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    request_key: Mapped[str]
    source: Mapped[str]
    kind: Mapped[str]
    event_id: Mapped[str | None]
    title: Mapped[str | None]
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    raw_text: Mapped[str | None]
    note: Mapped[str] = mapped_column(server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
