"""핏 글로비 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW


class WorkoutExercise(Base):
    """wger 운동 사전. seed_exercises.py가 미리 채우고, 실행 중에는 읽기만 한다."""

    __tablename__ = "workout_exercises"
    __table_args__ = (
        CheckConstraint("category in ('상체', '하체', '유산소', '코어')"),
    )

    # wger ID. 우리가 만들지 않는다
    exercise_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name_en: Mapped[str]
    # 한국어 줄임말. 예: {벤치,벤치프레스}
    aliases_ko: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'")
    )
    category: Mapped[str]


class WorkoutLog(Base):
    """사용자가 적은 운동 기록. 원문은 이 테이블에만 둔다."""

    __tablename__ = "workout_logs"
    __table_args__ = (
        UniqueConstraint("installation_id", "input_key"),
        CheckConstraint("category in ('상체', '하체', '유산소', '코어')"),
        CheckConstraint("parse_status in ('pending', 'ok', 'needs_review')"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    # 같은 저장 요청이면 같은 값. 저장 버튼을 두 번 눌러도 하나만 생긴다
    input_key: Mapped[str]
    category: Mapped[str]  # 사용자가 누른 부위 버튼
    raw_text: Mapped[str]  # 예: 벤치 5x5 60
    done_on: Mapped[date]  # 운동한 날 (서울 날짜)
    parse_status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)  # 기록한 시각
