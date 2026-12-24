"""핏 글로비 테이블의 모델. sql 폴더의 .sql과 같아야 한다 (tests/core/test_models.py가 확인)."""

from sqlalchemy import CheckConstraint, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base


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
