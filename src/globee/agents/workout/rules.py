"""판단 규칙. DB, LangGraph, 외부 도구를 모르는 계산만 둔다."""

from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from enum import StrEnum


class Nudge(StrEnum):
    """decide가 돌려주는 값. NONE이 아니면 오늘 운동을 제안한다."""

    NONE = "none"  # 말 걸지 않음: 오늘 이미 했거나, 목표를 채웠거나, 여유가 있음
    GAP = "gap"  # 3일 공백: 마지막 운동(기록이 없으면 설치한 날)부터 3일 이상 지남
    BEHIND = "behind"  # 주간 미달: 남은 날(오늘 포함)을 매일 해야 목표를 채울 수 있음


GAP_DAYS = 3  # 마지막 운동 후 이만큼 지나면 말을 건다


def decide(
    today: date,
    done_days: Iterable[date],
    weekly_goal: int,
    installed_on: date,
) -> Nudge:
    """오늘 말을 걸지 정한다. 위에서부터 먼저 맞는 규칙이 이긴다.

    done_days는 서울 날짜(date)로 받는다. 같은 날이 여러 번 있어도 하루로 센다.
    """
    # 오늘 이후 기록은 처음에 한 번만 거른다 (지난 날짜로 다시 볼 때 섞일 수 있음)
    days = {d for d in done_days if d <= today}
    monday = today - timedelta(days=today.weekday())
    this_week = sum(1 for d in days if d >= monday)

    # 1. 오늘 이미 운동했으면 오늘은 조용히 있는다 (같은 날 또 해도 하루로 셈)
    if today in days:
        return Nudge.NONE

    # 2. 주간 목표를 채웠으면 3일을 쉬어도 조용히 있는다
    if this_week >= weekly_goal:
        return Nudge.NONE

    # 3. 3일 공백. 기록이 없으면 설치한 날부터 센다
    last = max(days) if days else installed_on
    if (today - last).days >= GAP_DAYS:
        return Nudge.GAP

    # 4. 남은 요일(오늘 포함)을 매일 해야 목표를 채울 수 있으면 지금 말한다
    remaining = weekly_goal - this_week
    days_left = 7 - today.weekday()
    if remaining >= days_left:
        return Nudge.BEHIND

    return Nudge.NONE


# 부위 고르기
def pick_part(
    today: date,
    sessions: Iterable[  # (날짜, 부위) 묶음. ex) [(MON, "상체"), (WED, "하체")]
        tuple[date, str]
    ],
    split: Sequence[str],  # 분할 순서. ex) ["상체", "하체", "유산소"]
) -> str:
    """오늘 제안할 부위 골라주는 함수"""
    # 1. 이번 주 월요일
    monday = today - timedelta(days=today.weekday())

    # 2. 부위마다 마지막으로 한 날 (dict)
    last_done_day: dict[str, date] = {}
    for day, part in sessions:
        if day > today:
            continue  # 오늘 이후 기록은 아직 안 한 것으로 본다
        if part not in last_done_day or day > last_done_day[part]:
            last_done_day[part] = day

    # 3. split 순서대로 보면서, 이번 주에 안 한 부위가 있으면 바로 return
    for part in split:
        if part not in last_done_day or last_done_day[part] < monday:
            return part

    # 4. 전부 했으면 가장 오래 안한 부위, 날짜가 같으면 분할 순서가 앞인 것 return
    return min(split, key=lambda part: last_done_day[part])
