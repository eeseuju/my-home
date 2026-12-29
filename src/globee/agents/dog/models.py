"""탐지견 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW


class DogListing(Base):
    """접수한 매물 글. 원문은 이 테이블에만 둔다."""

    __tablename__ = "dog_listings"
    __table_args__ = (
        UniqueConstraint("installation_id", "business_key"),
        CheckConstraint("attempt >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    business_key: Mapped[str]  # 글의 지문. 같은 글이면 같다
    raw_text: Mapped[str | None]  # 암호화 전에 넣은 글에만 있다
    visit_at: Mapped[datetime | None]  # 비우면 24시간 뒤에 오는 첫 토요일 11시
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    raw_text_enc: Mapped[bytes | None]  # 7일이 지나면 비운다
    key_id: Mapped[str | None]
    raw_saved_at: Mapped[datetime] = mapped_column(server_default=NOW)


class DogTradeMonth(Base):
    """구·주택 유형별 한 달치 매매 실거래가. 공개 자료라 설치를 가리지 않는다."""

    __tablename__ = "dog_trade_months"

    house_type: Mapped[str] = mapped_column(primary_key=True)
    lawd_cd: Mapped[str] = mapped_column(primary_key=True)
    ym: Mapped[str] = mapped_column(primary_key=True)
    trades: Mapped[list] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(server_default=NOW)


class DogRentMonth(Base):
    """구·주택 유형별 한 달치 전월세 실거래가."""

    __tablename__ = "dog_rent_months"

    house_type: Mapped[str] = mapped_column(primary_key=True)
    lawd_cd: Mapped[str] = mapped_column(primary_key=True)
    ym: Mapped[str] = mapped_column(primary_key=True)
    trades: Mapped[list] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(server_default=NOW)


class DogCheck(Base):
    """검사 결과. 실행 하나에 한 줄이다. 원문은 넣지 않는다."""

    __tablename__ = "dog_checks"

    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    listing_id: Mapped[UUID] = mapped_column(
        ForeignKey("dog_listings.id", ondelete="CASCADE")
    )
    grade: Mapped[str]
    ratio: Mapped[float | None]
    info: Mapped[dict] = mapped_column(JSONB)
    verdict: Mapped[dict] = mapped_column(JSONB)
    checked_at: Mapped[datetime] = mapped_column(server_default=NOW)


class DogAsk(Base):
    """모자란 값을 묻는 매물. 다시 검사할 때는 글을 다시 읽지 않고 info를 쓴다."""

    __tablename__ = "dog_asks"

    listing_id: Mapped[UUID] = mapped_column(
        ForeignKey("dog_listings.id", ondelete="CASCADE"), primary_key=True
    )
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    info: Mapped[dict] = mapped_column(JSONB)
    step: Mapped[int] = mapped_column(server_default=text("1"))
    field: Mapped[str | None]  # 지금 묻는 칸. 비어 있으면 더 묻지 않는다
