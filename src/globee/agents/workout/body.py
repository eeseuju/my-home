"""소유자의 몸 측정값을 저장하고 기간별 변화를 계산한다."""

from datetime import date, datetime, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, distinct, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.workout.models import WorkoutBodyMetric, WorkoutLog
from globee.core.errors import InvalidInput

SEOUL = ZoneInfo("Asia/Seoul")
M = WorkoutBodyMetric
VALUES = ("weight_kg", "body_fat_pct", "skeletal_muscle_kg", "bmi")
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class BodyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    weight_kg: Positive
    height_cm: int | None = Field(default=None, gt=0, le=2147483647)
    body_fat_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    skeletal_muscle_kg: Positive | None = None


def calculate_bmi(weight_kg: float, height_cm: int) -> float:
    return weight_kg / (height_cm / 100) ** 2


def measurement(row: WorkoutBodyMetric) -> dict:
    return {
        "measured_on": row.measured_on.isoformat(),
        "height_cm": row.height_cm,
        **{key: getattr(row, key) for key in VALUES},
    }


def compare(latest: WorkoutBodyMetric, prior: WorkoutBodyMetric) -> dict:
    def delta(key: str) -> float | None:
        current, previous = getattr(latest, key), getattr(prior, key)
        return None if current is None or previous is None else current - previous

    return {
        "from": prior.measured_on.isoformat(),
        "to": latest.measured_on.isoformat(),
        "changes": {key: delta(key) for key in VALUES},
    }


class BodyMetrics:
    def save(
        self, session: Session, installation: UUID, day: date, payload: dict
    ) -> dict:
        if day > datetime.now(SEOUL).date():
            raise InvalidInput("미래 날짜에는 측정값을 저장할 수 없어요.")
        try:
            data = BodyInput.model_validate(payload)
        except ValidationError:
            raise InvalidInput(
                "몸무게·키·골격근량은 양수, 체지방률은 0~100으로 입력해 주세요."
            ) from None

        height = data.height_cm
        if height is None:
            heights = select(M.height_cm).where(M.installation_id == installation)
            height = session.scalar(heights.where(M.measured_on == day))
            if height is None:
                height = session.scalar(heights.order_by(M.measured_on.desc()).limit(1))
        if height is None:
            raise InvalidInput("첫 측정에는 키를 입력해 주세요.")
        bmi = calculate_bmi(data.weight_kg, height)
        if not 0 < bmi < float("inf"):
            raise InvalidInput("몸무게와 키를 확인해 주세요.")

        values = data.model_dump() | {"height_cm": height, "bmi": bmi}
        statement = insert(M).values(
            installation_id=installation, measured_on=day, **values
        )
        row = session.scalars(
            statement.on_conflict_do_update(
                index_elements=[M.installation_id, M.measured_on], set_=values
            ).returning(M),
            execution_options={"populate_existing": True},
        ).one()
        return measurement(row)

    def list(self, session: Session, installation: UUID) -> list[dict]:
        rows = session.scalars(
            select(M)
            .where(M.installation_id == installation)
            .order_by(M.measured_on.desc())
        )
        return [measurement(row) for row in rows]

    def delete(self, session: Session, installation: UUID, day: date) -> None:
        session.execute(
            delete(M).where(M.installation_id == installation, M.measured_on == day)
        )

    def report(self, session: Session, installation: UUID) -> dict:
        today = datetime.now(SEOUL).date()
        query = (
            select(M)
            .where(M.installation_id == installation, M.measured_on <= today)
            .order_by(M.measured_on.desc())
        )
        rows = list(session.scalars(query.limit(2)))
        trend = list(
            session.scalars(query.where(M.measured_on >= today - timedelta(days=89)))
        )
        periods = {}
        for days in (30, 90):
            start = today - timedelta(days=days - 1)
            points = [row for row in reversed(trend) if row.measured_on >= start]
            logs = (
                select(WorkoutLog.category, WorkoutLog.done_on)
                .where(
                    WorkoutLog.installation_id == installation,
                    WorkoutLog.done_on.between(start, today),
                )
                .subquery()
            )
            by_part = session.execute(
                select(logs.c.category, func.count()).group_by(logs.c.category)
            )
            periods[str(days)] = {
                "from": start.isoformat(),
                "to": today.isoformat(),
                "measurements": [measurement(row) for row in points],
                "comparison": compare(points[-1], points[0])
                if len(points) > 1
                else None,
                "workout_days": session.scalar(
                    select(func.count(distinct(logs.c.done_on)))
                ),
                "workouts_by_category": {
                    category: count for category, count in by_part
                },
            }
        return {
            "latest": measurement(rows[0]) if rows else None,
            "previous_comparison": compare(*rows) if len(rows) == 2 else None,
            "periods": periods,
        }
