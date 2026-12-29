"""친밀도 점수. 저장한 기록을 처음부터 따라가며 계산한다. 매일 깎는 작업은 없다."""

from collections.abc import Sequence
from datetime import date, datetime
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
POINTS = 10  # 한 번에 오르는 점수. 간식 하나도 같다
SNACK = "snack"  # 간식을 준 기록의 이유. 이것으로는 간식이 생기지 않는다
MAX_SCORE = 100  # 화면의 친밀도 막대와 같다
# (마지막 활동 뒤 며칠째부터, 하루에 깎는 점수). 빈 값이면 떨어지지 않는다
Decay = tuple[tuple[int, int], ...]
DECAY: Decay = ((3, 0), (7, 0))  # 기본은 안 떨어진다. 설정으로 켤 수 있다


def score(
    events: Sequence[tuple[datetime, int]], now: datetime, decay: Decay = DECAY
) -> int:
    """events는 (시각, 점수)를 오래된 것부터. 날짜는 서울 기준으로 센다."""
    total = 0
    last: date | None = None
    for at, points in events:
        day = at.astimezone(SEOUL).date()
        if last is not None:  # 예전에 쉰 만큼도 센다
            total = max(0, total - _lost((day - last).days, decay))
        total = min(MAX_SCORE, total + points)
        last = day
    if last is not None:
        total = max(0, total - _lost((now.astimezone(SEOUL).date() - last).days, decay))
    return total


def _lost(gap: int, decay: Decay) -> int:
    """gap일 쉰 동안 깎이는 점수. 날마다 그날에 맞는 가장 늦은 단계를 쓴다."""
    return sum(
        next((loss for start, loss in reversed(decay) if day >= start), 0)
        for day in range(1, gap + 1)
    )
