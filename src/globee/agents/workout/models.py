"""핏 글로비 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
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


class WorkoutSessionItem(Base):
    """기록을 LLM이 구조화한 운동 한 줄. 같은 기록에 같은 운동이 두 줄 있을 수 있어 id를 따로 둔다."""

    __tablename__ = "workout_session_items"
    __table_args__ = (
        CheckConstraint("sets between 1 and 20"),
        CheckConstraint("reps between 1 and 100"),
        CheckConstraint("weight_kg between 0 and 500"),
        CheckConstraint("minutes between 1 and 600"),
        CheckConstraint("sets is not null or reps is not null or minutes is not null"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    log_id: Mapped[UUID] = mapped_column(ForeignKey("workout_logs.id"))
    exercise_id: Mapped[int] = mapped_column(
        ForeignKey("workout_exercises.exercise_id")
    )
    sets: Mapped[int | None]
    reps: Mapped[int | None]
    weight_kg: Mapped[float | None]  # 맨몸 운동은 비운다
    minutes: Mapped[int | None]  # 유산소


class WorkoutQuestion(Base):
    """기록에서 빠진 것을 묻는 질문. 기록 하나에 한 번만 묻는다."""

    __tablename__ = "workout_questions"
    __table_args__ = (CheckConstraint("status in ('open', 'answered', 'skipped')"),)

    log_id: Mapped[UUID] = mapped_column(
        ForeignKey("workout_logs.id"), primary_key=True
    )
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    items: Mapped[list[dict]] = mapped_column(JSONB)  # 나눈 운동 목록. 원문은 없다
    asked_on: Mapped[date]  # 물어본 날 (서울 날짜)
    status: Mapped[str] = mapped_column(server_default=text("'open'"))


class WorkoutBodyMetric(Base):
    """몸 기록. 웹에 직접 입력한다. LLM, 승인 카드, 알림, 감사로그에는 넣지 않는다."""

    __tablename__ = "workout_body_metrics"
    __table_args__ = (
        UniqueConstraint("installation_id", "measured_on"),
        CheckConstraint("weight_kg > 0"),
        CheckConstraint("body_fat_pct between 0 and 100"),
        CheckConstraint("skeletal_muscle_kg > 0"),
        CheckConstraint("height_cm > 0"),
        CheckConstraint("bmi > 0"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    measured_on: Mapped[date]  # 잰 날 (서울 날짜)
    weight_kg: Mapped[float]
    body_fat_pct: Mapped[float | None]  # 인바디. 없어도 됨
    skeletal_muscle_kg: Mapped[float | None]  # 인바디. 없어도 됨
    height_cm: Mapped[int]
    bmi: Mapped[float]  # 코드로 계산
