"""정리 요정 테이블의 모델. sql 폴더의 .sql과 같아야 한다."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW

EMPTY = text("''")
NONE = text("'{}'")


class OrganizerInterest(Base):
    __tablename__ = "organizer_interests"
    __table_args__ = (
        UniqueConstraint("installation_id", "sheet_key"),
        CheckConstraint("kind in ('restaurant', 'gift', 'outing', 'home', 'unknown')"),
        CheckConstraint("price_won >= 0"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    sheet_key: Mapped[str]
    kind: Mapped[str]
    title: Mapped[str]
    place: Mapped[str] = mapped_column(server_default=EMPTY)
    price_won: Mapped[int | None]
    supplies: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=NONE)
    source_url: Mapped[str] = mapped_column(server_default=EMPTY)
    synced_at: Mapped[datetime] = mapped_column(server_default=NOW)
    note: Mapped[str] = mapped_column(server_default=EMPTY)


class OrganizerPlace(Base):
    """음식관광 DB에서 옮겨 둔 서울 식당."""

    __tablename__ = "organizer_places"
    __table_args__ = (CheckConstraint("price_won > 0"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str]
    address: Mapped[str]
    lot_address: Mapped[str] = mapped_column(server_default=EMPTY)
    lat: Mapped[float]
    lon: Mapped[float]
    category: Mapped[str] = mapped_column(server_default=EMPTY)
    hours: Mapped[str] = mapped_column(server_default=EMPTY)
    menus: Mapped[list[dict]] = mapped_column(JSONB)
    price_won: Mapped[int]
    fetched_at: Mapped[datetime] = mapped_column(server_default=NOW)


class OrganizerLandmark(Base):
    __tablename__ = "organizer_landmarks"

    name: Mapped[str] = mapped_column(primary_key=True)
    lat: Mapped[float]
    lon: Mapped[float]


class OrganizerPlan(Base):
    __tablename__ = "organizer_plans"
    __table_args__ = (
        UniqueConstraint("installation_id", "source_key"),
        CheckConstraint("kind in ('friend', 'gift', 'weekend')"),
        CheckConstraint("budget_won >= 0"),
        CheckConstraint(
            "status in ('deciding', 'asking', 'recommending', 'timing',"
            " 'preparing', 'handed', 'stopped')"
        ),
        CheckConstraint("round >= 1"),
        CheckConstraint("terms_round >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    source_key: Mapped[str]
    kind: Mapped[str]
    calendar_event_id: Mapped[str | None]
    event_title: Mapped[str] = mapped_column(server_default=EMPTY)
    target_date: Mapped[date]
    answer: Mapped[str]
    area: Mapped[str] = mapped_column(server_default=EMPTY)
    category: Mapped[str] = mapped_column(server_default=EMPTY)
    budget_won: Mapped[int | None]
    status: Mapped[str]
    round: Mapped[int] = mapped_column(server_default=text("1"))
    remind_on: Mapped[date | None]
    snoozed: Mapped[bool] = mapped_column(server_default=text("false"))
    terms_round: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class OrganizerCandidate(Base):
    __tablename__ = "organizer_candidates"
    __table_args__ = (UniqueConstraint("plan_id", "round", "seq"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    plan_id: Mapped[UUID] = mapped_column(ForeignKey("organizer_plans.id"))
    interest_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizer_interests.id")
    )
    round: Mapped[int]
    seq: Mapped[int]
    title: Mapped[str]
    place: Mapped[str] = mapped_column(server_default=EMPTY)
    url: Mapped[str] = mapped_column(server_default=EMPTY)
    reason: Mapped[str] = mapped_column(server_default=EMPTY)
    supplies: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=NONE)
    selected: Mapped[bool] = mapped_column(server_default=text("false"))
