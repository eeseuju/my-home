"""운동 제안에서 사용할 빈 시간과 루틴 카드."""

from collections.abc import Callable
from datetime import datetime, timedelta

from globee.adapters.open_meteo import SlotForecast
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


def workout_place(
    part: str, config: WorkoutConfig, forecast: SlotForecast | None
) -> tuple[str, str]:
    """승인 카드에 표시할 장소와 판단 근거."""
    cardio = part == "유산소"
    indoor = "러닝머신" if cardio else "실내 운동"
    if forecast is None:
        return "헬스장", f"예보를 확인하지 못해 {indoor}을 제안해요."
    if forecast.snowfall_cm >= config.snow_cm_per_h:
        return "집", "폭설 예보로 홈트를 제안해요."
    if forecast.celsius <= config.cold_celsius:
        return "집", "한파 예보로 홈트를 제안해요."
    if forecast.precipitation_mm >= config.rain_mm_per_h:
        return "헬스장", f"강수 예보로 {indoor}을 제안해요."
    if cardio:
        return "야외", "강수량과 기온이 설정 범위에 있어 야외 러닝을 제안해요."
    return "헬스장", "예보에서 폭설이나 한파가 예상되지 않아 헬스장을 제안해요."


_HOME_MOVES = {
    "상체": ("벽 푸시업", "팔 돌리기"),
    "하체": ("맨몸 스쿼트", "제자리 뒤꿈치 들기"),
    "유산소": ("제자리 걷기", "옆으로 걷기"),
    "코어": ("데드버그", "버드독"),
}


def home_routine(part: str) -> str:
    moves = "\n".join(f"• {move}" for move in _HOME_MOVES[part])
    return "맨몸 홈트\n" + moves
