"""판정 규칙. DB, LangGraph, 외부 도구를 모르는 계산만 둔다."""

import hashlib
import unicodedata
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")

DANGER = "🔴 위험"
CAUTION = "🟡 주의"
CLEAR = "🟢 특이 신호 없음"
UNKNOWN = "⚪ 근거 부족"


def listing_key(text: str) -> str:
    """띄어쓰기나 줄바꿈만 다른 글은 같은 매물로 본다."""
    cleaned = "".join(unicodedata.normalize("NFKC", text).split())
    return "listing:" + hashlib.sha256(cleaned.encode()).hexdigest()


def judge_ratio(
    deposit: int,
    prices: list[int],
    same_lot: bool,
    danger: int = 80,
    caution: int = 70,
    minimum: int = 3,
) -> tuple[str, float | None]:
    """전세가율(보증금 ÷ 비교 거래의 가운데 값)로 (등급, 전세가율 %)을 정한다."""
    if len(prices) < minimum:
        return UNKNOWN, None
    price = median(prices)
    ratio = round(deposit * 100 / price, 1)  # 보여 주기만 한다
    # 비교는 반올림하기 전 값으로 한다. 79.99%가 80%로 바뀌면 등급이 달라진다
    if deposit * 100 >= price * danger:
        return DANGER, ratio
    if deposit * 100 >= price * caution or not same_lot:
        return CAUTION, ratio  # 같은 동 시세로만 비교했으면 🟢를 주지 않는다
    return CLEAR, ratio


def visit_time(now: datetime, wanted: datetime | None) -> datetime:
    """방문 시각을 안 적었으면 24시간 뒤에 오는 첫 토요일 11시."""
    if wanted:
        return wanted.astimezone(SEOUL)
    earliest = now.astimezone(SEOUL) + timedelta(days=1)
    saturday = earliest + timedelta(days=(5 - earliest.weekday()) % 7)
    visit = saturday.replace(hour=11, minute=0, second=0, microsecond=0)
    return visit if visit >= earliest else visit + timedelta(days=7)
