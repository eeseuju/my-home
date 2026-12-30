"""정리 요정의 판단 규칙. DB, LLM, 외부 API를 모른다."""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
REMIND_AT = timedelta(hours=9)  # 아침 9시에 다시 묻는다
TAGGED = re.compile(r"^\s*\[[^\]]+\]")  # [운동], [전세], [모임]: 요정이 만든 일정

# 시트의 열 이름. Muse가 어떤 이름으로 적어도 되게 여러 개를 받는다. 앞의 것이 먼저다
COLUMNS = {
    "title": ("이름", "제목", "장소명", "활동명", "상품명", "name", "title"),
    "kind": ("종류", "분류", "유형", "카테고리", "category", "kind", "type"),
    "place": (
        "위치/주소",
        "주소",
        "위치",
        "지역",
        "동네",
        "장소",
        "address",
        "location",
        "place",
    ),
    "price": ("예산", "가격", "금액", "price", "budget"),
    "supplies": ("준비물", "재료", "supplies"),
    "hours": ("날짜·운영시간", "운영시간", "날짜", "기간"),
    "memo": ("가격/메모", "메모", "설명"),
    "status": ("상태",),
    "url": ("인스타링크", "원본링크", "링크", "출처", "url", "link", "source"),
}
KINDS = {  # 종류 칸의 글자에 이 말이 있으면. 위에서부터 본다
    "recipe": ("레시피", "요리법", "recipe"),
    "gift": ("선물", "상품", "쇼핑", "gift"),
    # "맛집"에도 "집"이 있어 home보다 먼저 본다
    "restaurant": (
        "먹거리",
        "음식점",
        "식당",
        "맛집",
        "카페",
        "술집",
        "주점",
        "이자카야",
        "와인",
        "레스토랑",
        "restaurant",
    ),
    "home": ("실내", "집", "diy", "만들기", "취미", "home"),
    "outing": (
        "동물",
        "체험",
        "행사",
        "전시",
        "공연",
        "야외",
        "외출",
        "여행",
        "장소",
        "축제",
        "event",
    ),
}
DONE = re.compile(r"다녀|완료|가봤|갔다|먹었|먹어봄|했음|취소")  # 상태 칸: 이미 끝난 것
PERIOD = re.compile(r"(\d{4}-\d{2}-\d{2})\s*[~-]\s*(\d{4}-\d{2}-\d{2})")
# 고른 답 -> 어울리는 종류
WANTED = {
    "meal": {"restaurant"},
    "gift": {"gift"},
    "out": {"outing", "restaurant"},
    "home": {"home"},
}


@dataclass
class Interest:
    sheet_key: str
    kind: str
    title: str
    place: str = ""
    price_won: int | None = None
    supplies: list[str] = field(default_factory=list)
    source_url: str = ""
    note: str = ""  # 운영시간과 메모


def is_tagged(title: str) -> bool:
    return bool(TAGGED.match(title))


def column(row: dict[str, str], name: str) -> str:
    """열 이름의 빈칸과 대소문자는 보지 않는다."""
    cells = {re.sub(r"\s", "", key).lower(): value for key, value in row.items()}
    return next((cells[c] for c in COLUMNS[name] if cells.get(c)), "")


def safe_url(value: str) -> str:
    """http 주소만 남긴다. 시트의 글은 믿지 않는다."""
    return value if re.fullmatch(r"https?://[^\s<>\"]{1,500}", value) else ""


def split_list(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,\n·/]", value) if part.strip()][:10]


def read_interest(row: dict[str, str]) -> Interest | None:
    """시트 한 줄. 이름이 없거나 레시피(냉장고 요정 몫)이거나 이미 다녀왔으면 None."""
    title = column(row, "title")[:100]
    label = column(row, "kind").lower()
    kind = next(
        (kind for kind, words in KINDS.items() if any(w in label for w in words)),
        "unknown",
    )
    if not title or kind == "recipe" or DONE.search(column(row, "status")):
        return None
    url = safe_url(column(row, "url"))
    place = column(row, "place")[:200]
    return Interest(
        # 줄 번호는 위에 줄을 끼우면 바뀌어서, 내용으로 구분한다
        sheet_key=hashlib.sha256(f"{title}|{place}|{url}".encode()).hexdigest(),
        kind=kind,
        title=title,
        place=place,
        price_won=parse_won(column(row, "price")),
        supplies=split_list(column(row, "supplies")),
        source_url=url,
        note=" / ".join(
            part[:200] for name in ("hours", "memo") if (part := column(row, name))
        ),
    )


def open_during(note: str, first: date, last: date) -> bool:
    """기간이 적힌 행사가 그날 열리는지. 기간을 읽을 수 없으면 참으로 두고 LLM이 본다."""
    found = PERIOD.search(note)
    if not found:
        return True
    try:
        start, end = (date.fromisoformat(value) for value in found.groups())
    except ValueError:
        return True
    return start <= last and end >= first


def parse_won(value: str) -> int | None:
    """'3만 5천원', '30,000', '5만' -> 원. 읽을 수 없으면 None."""
    text = re.sub(r"[,\s원]", "", value)
    found = re.fullmatch(r"(?:(\d+(?:\.\d+)?)만)?(?:(\d+)천)?(\d+)?", text)
    if not text or not found:
        return None
    man, thousand, rest = found.groups()
    won = int(float(man or 0) * 10_000) + int(thousand or 0) * 1000 + int(rest or 0)
    return won if won <= 100_000_000 else None


def fits(kind: str, price: int | None, answer: str, budget: int | None) -> bool:
    """종류나 가격이 분명히 다르면 거짓. 모르는 것은 LLM이 보도록 남긴다."""
    if kind != "unknown" and kind not in WANTED[answer]:
        return False
    return price is None or budget is None or price <= budget


def days_to_scan(today: date, lead: int) -> list[date]:
    """내일부터 lead일 뒤까지. lead가 7 이상이면 토요일이 꼭 들어간다."""
    return [today + timedelta(days=n) for n in range(1, lead + 1)]


def remind_day(now: datetime, target: date) -> date:
    """다시 물을 날. 보통 내일이고, 당일에는 알리지 않으므로 전날을 넘기지 않는다."""
    return min(now.date() + timedelta(days=1), target - timedelta(days=1))


def asked_day(now: datetime, remind: date, target: date, snoozed: bool) -> date | None:
    """질문 카드가 어느 날의 것인지. 아침 9시마다 날이 바뀌어 새 카드가 된다.

    미뤄 둔 질문은 알릴 날의 9시까지 None이다. 당일에는 전날 카드를 그대로 둔다.
    """
    turn = min((now - REMIND_AT).date(), target - timedelta(days=1))
    if turn >= remind:
        return turn
    return None if snoozed else remind - timedelta(days=1)


def read_time(day: str, clock: str, hours: str, saturday: date) -> tuple[datetime, ...]:
    """주말 시간 답 -> (시작, 끝). 틀리면 ValueError."""
    offset = {"토": 0, "일": 1}.get(day.strip()[:1])
    found = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?시?", clock.strip())
    if offset is None or not found:
        raise ValueError
    length = float(hours.strip().removesuffix("시간") or 2)
    if not 0.5 <= length <= 12:
        raise ValueError
    at = time(int(found[1]), int(found[2] or 0), tzinfo=SEOUL)
    start = datetime.combine(saturday + timedelta(days=offset), at)
    return start, start + timedelta(hours=length)


def shop_link(name: str) -> str:
    """상품을 찾는 네이버 쇼핑 검색 주소. API가 아니라 링크다."""
    return f"https://search.shopping.naver.com/search/all?query={quote(name)}"
