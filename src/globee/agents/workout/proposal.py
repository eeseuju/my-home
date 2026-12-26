"""운동 제안에서 사용할 빈 시간과 루틴 카드."""

from collections.abc import Callable
from datetime import datetime, timedelta

from globee.agents.workout.config import WorkoutConfig
from globee.agents.workout.models import WorkoutExercise, WorkoutSessionItem


def first_slot(
    now: datetime,
    config: WorkoutConfig,
    duration: timedelta,
    busy: Callable[[datetime, datetime], list[tuple[datetime, datetime]]],
) -> tuple[datetime, datetime] | None:
    padding = timedelta(minutes=config.travel_minutes)
    sleep = config.sleep_window
    for days_ahead in (0, 1):
        day = now.date() + timedelta(days=days_ahead)
        window = config.weekend_window if day.weekday() >= 5 else config.weekday_window
        start = datetime.combine(day, window.start, now.tzinfo)
        end = datetime.combine(day, window.end, now.tzinfo)
        candidate = max(
            start, now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        )
        if candidate + duration > end:
            continue
        blocked = [
            (begin - padding, finish + padding)
            for begin, finish in busy(candidate - padding, end + padding)
        ]
        for sleep_day in (day - timedelta(days=1), day):
            wake_day = sleep_day + timedelta(days=int(sleep.end < sleep.start))
            blocked.append(
                (
                    datetime.combine(sleep_day, sleep.start, now.tzinfo),
                    datetime.combine(wake_day, sleep.end, now.tzinfo),
                )
            )
        for begin, finish in sorted(blocked):
            if candidate + duration <= begin:
                break
            candidate = max(candidate, finish)
        if candidate + duration <= end:
            return candidate, candidate + duration
    return None


def routine_line(item: WorkoutSessionItem, exercise: WorkoutExercise) -> str:
    name = (exercise.aliases_ko or [exercise.name_en])[0]
    values = [
        f"{item.sets}세트" if item.sets is not None else "",
        f"{item.reps}회" if item.reps is not None else "",
        f"{item.weight_kg:g}kg" if item.weight_kg is not None else "",
        f"{item.minutes}분" if item.minutes is not None else "",
    ]
    return " · ".join([name, *filter(None, values)])
