"""판정 규칙. DB, LangGraph, 외부 도구를 모르는 계산만 둔다."""

import hashlib
import re
import unicodedata
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from globee.agents.dog.schema import ListingInfo

SEOUL = ZoneInfo("Asia/Seoul")

DANGER = "🔴 위험"
CAUTION = "🟡 주의"
CLEAR = "🟢 특이 신호 없음"
UNKNOWN = "⚪ 근거 부족"


def listing_key(text: str) -> str:
    """띄어쓰기나 줄바꿈만 다른 글은 같은 매물로 본다."""
    cleaned = "".join(unicodedata.normalize("NFKC", text).split())
    return "listing:" + hashlib.sha256(cleaned.encode()).hexdigest()


# 휴대전화, 지역번호, 인터넷·안심 번호. +82와 괄호도 본다
_PHONE = re.compile(
    r"(?<![\d+])(?:\+82[-. _/·]*(?:\(0\))?0?|\(?0)"
    r"(?:1[016789]|2|[3-6]\d|70|50\d)[-. _/·)]{0,3}\d{3,4}[-. _/·]{0,3}\d{4}(?!\d)"
)
# 숫자 뒤에 이것이 오면 금액이 아니다. '2억 1000호', '전세 49㎡'
# 단위는 띄어 써도 보지만, 다른 숫자는 붙어 있을 때만 본다 ('29,000 3층'은 금액)
_NOT_MONEY = r"(?!\s*(?:층|㎡|m|평|년|호|동(?![향남북])|번|세대|가구|개|원(?!룸)|미터)|-|[.,]?\d)"
# 숫자 뒤에 이것이 오면 금액이 아니라 다른 것을 센 것이다
_UNITS = (
    r"(?:층|㎡|m|제곱|헤베|평|년|월(?!세)|일|시|분(?!양)|호|동(?![향남북])|번|세대|가구|개"
    r"|룸|베이|인|원(?!룸)|미터|%|[-~/]|[.,]\d)"
)
_NOT_UNIT = r"(?!\d|\s*" + _UNITS + ")"
# 억 뒤에 남은 말이 금액의 일부일 수 있다. 일부만 읽으면 보증금이 줄어 안전해 보인다
_LEFT_OVER = re.compile(
    r"\s*(?:(?:\+|&|하고도?|에다가?|플러스|더하기|그리고)\s*[\d일이삼사오육칠팔구천백반]"
    r"|반(?:(?![가-힣])|이에|이예|입니|정도|쯤)"
    r"|대(?![가-힣])|대?\s*(?:초|중|후)반|여(?:(?![가-힣])|\s*원)"
    r"|[천백]\s*만|천\s*[일이삼사오육칠팔구]\s*백"
    r"|[일이삼사오육칠팔구]\s*[천백](?![시동역호])"
    r"|(?:이\s*)?(?:조금|약간|살짝)?\s*(?:넘|남짓|초과|이상)|조금\s*더"
    # 단위가 없는 숫자. '2억 50'은 50만원인지 월세 50인지 모른다
    r"|,?\s*(?!20\d\d\.)\d+(?:,\d{3})*(?:\.\d+)?(?!\d|[.,]\d)(?!\s*" + _UNITS + "))"
)
# 금액 앞이 '억'으로 끝나면 '이억 4천', '2억하고 4천'의 뒷부분이다
_AFTER_EOK = re.compile(
    r"억\s*(?:원\s*)?(?:\+|&|하고도?|에다가?|플러스|더하기|그리고)?\s*$"
)
# 자릿수를 제한한다. 긴 숫자는 앞의 (?<![\d,.]) 때문에 뒷부분만 읽히지도 않는다
_AMOUNT = re.compile(
    r"(?<![\d,.])(?:"
    r"(?P<eok>\d{1,4}(?:\.\d{1,4})?)\s*억"
    r"(?:\s*(?P<cheon>\d)\s*천)?(?:\s*(?P<baek>\d)\s*백)?"
    # '만'이 붙거나, 천 뒤의 세 자리, 천이 없을 때의 네 자리만 이어 읽는다
    r"(?:\s*(?P<rest>(?:\d{1,4}|\d,\d{3})(?=\s*만)"
    r"|(?(cheon)\d{3}|\d,?\d{3})"
    + _NOT_MONEY
    + r"|(?(cheon)(?!)|\d{3})"
    + _NOT_UNIT
    + r"))?"
    r"|(?P<cheon2>\d)\s*천(?:\s*(?P<baek2>\d)\s*백)?(?!\s*원)"
    r"|(?P<man>\d[\d,]{0,8})\s*만"
    r"|(?P<won>\d[\d,]{6,14})\s*원"
    r")"
)
# 단위 없는 숫자는 전세·보증금 바로 뒤에서만 만원으로 읽는다
_BARE = re.compile(
    r"(?:전세금|전세가|전세|보증금)\s*:?\s*"
    r"(?P<bare>\d{1,3}(?:,\d{3}){1,2}|\d{3,6})(?!\s*[억천만])" + _NOT_MONEY
)
_RENT_MARK = re.compile(
    r"월\s*세|월\s*차임|(?<!\d)월\s*[:.]?\s*\d|/\s*\d|\d\s*/|반\s*전|렌트"
    r"|\d\s*[억천만]?\s*원?\s*에\s*\d(?!\d*\s*(?:층|호|룸|개))"
)
# 보증금 바로 뒤의 '1000-50', '1000~50', '1000 50'은 보증금과 월세다
_DEPOSIT = r"(?:보증금|전세금|전세가|전세)\s*:?\s*\d[\d,]{0,8}(?:\s*만)?(?:\s*원)?"
_NOT_RENT = (
    r"(?!\s*(?:층|㎡|m|평|년|월(?!세)|일|시(?![세설청장내])|호|동(?![향남북])|번|세대|가구|개|룸|분|미터|타입|억|%)"
    r"|-|[.,]?\d)"
)
_RENT_DASH = re.compile(_DEPOSIT + r"\s*[-~]\s*\d{1,3}(?:\s*만)?" + _NOT_RENT)
_RENT_SPACE = re.compile(_DEPOSIT + r"\s+\d{2,3}(?:\s*만)?" + _NOT_RENT)
# 금액 바로 앞의 말이 이것이면 보증금이 아니다. '전세 시세'는 보증금일 수 있어 남긴다
_NOT_DEPOSIT = re.compile(
    r"(?:매매가?|(?<!전세)(?<!전세 )시세|융자금?|근저당권?(?:\s*설정)?|채권최고액"
    r"|대출금?|권리금|분양가|감정가)(?:\s*(?:은|는|이|가|액))?\s*[:=(]?\s*(?:약\s*)?$"
)
# '입주 3/1' 같은 날짜는 '1000/50' 모양의 월세 표시가 아니다
_MOVE_IN = re.compile(
    r"입주일?\s*:?\s*\d{1,2}/\d{1,2}(?![\d/])"
    r"|(?<![\d/])\d{1,2}/\d{1,2}\s*(?:부터\s*)?입주"
)
# 면적은 '전용'이라고 적힌 것만 인정한다. 공급면적으로 시세를 구하면 전세가율이 낮게 나온다.
# NFKC를 거친 글이라 ㎡는 m2다
_NUMBER = r"(?<![\d.])(\d{1,3}(?:\.\d+)?)"
_UNIT = r"\s*(m2|제곱\s*미터|평방\s*미터|평)"
_AREAS = (
    re.compile(r"전용\s*(?:면적)?\s*[:=]?\s*(?:약\s*)?" + _NUMBER + _UNIT, re.I),
    re.compile(_NUMBER + _UNIT + r"\s*\(\s*전용", re.I),  # 49m2(전용)
    re.compile(r"전용\s*(?:면적)?\s*\((m2|평)\)\s*[:=]?\s*" + _NUMBER, re.I),
)
_FLOOR = re.compile(
    r"(지하\s*|(?<![a-z])B)?(?<![\d.])(\d{1,3})(?:\s*/\s*(\d{1,3}))?\s*(?:층|F(?![a-z]))",
    re.I,
)
_HOUSE_WORDS = {
    "아파트": r"아파트|(?<![a-z])APT",
    "연립다세대": r"빌라|연립|다세대|도시형",
    "오피스텔": r"오피스\s*텔|아파텔",
    "단독다가구": r"단독|다가구",
}
_PLACE = ("동", "읍", "면", "리", "로", "길", "가")
_REGION = ("시", "도", "구", "군")
_SHORT_REGION = frozenset(
    "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주".split()
)


def hide_phones(text: str) -> str:
    """LLM에 보내기 전에 전화번호를 가린다."""
    return _PHONE.sub("(전화번호)", unicodedata.normalize("NFKC", text))


def amounts(text: str) -> set[int]:
    """글에 적힌 금액을 만원 단위로. 일부만 읽히는 금액은 넣지 않는다."""
    return _read_amounts(text)[0]


def _read_amounts(text: str) -> tuple[set[int], bool]:
    """(금액들, 다 읽지 못해 버린 금액이 있는지)."""
    text = unicodedata.normalize("NFKC", text)
    found = {int(m["bare"].replace(",", "")) for m in _BARE.finditer(text)}
    partly = False
    for m in _AMOUNT.finditer(text):
        before = text[max(0, m.start() - 20) : m.start()]
        tail = re.sub(r"^\s*만?(?:\s*원(?!룸))?", "", text[m.end() :])
        if _AFTER_EOK.search(before) or (m["eok"] and _LEFT_OVER.match(tail)):
            partly = True
            continue
        if _NOT_DEPOSIT.search(before):
            continue
        part = {
            key: (value or "0").replace(",", "") for key, value in m.groupdict().items()
        }
        won = round(float(part["eok"]) * 10000) + int(part["rest"]) + int(part["man"])
        won += (int(part["cheon"]) + int(part["cheon2"])) * 1000
        won += (int(part["baek"]) + int(part["baek2"])) * 100
        found.add(won + int(part["won"]) // 10000)
    return found, partly


def _name_of(word: str) -> str:
    """주소 한 마디에서 괄호, 쉼표, 뒤의 번지를 뗀 이름. 번지뿐이면 빈 글."""
    return re.sub(r"(?:산?\d[\d-]*(?:번지)?|번지)$", "", word.strip("(),."))


def _place_name(word: str) -> str | None:
    """동·읍·면·도로 이름이면 그 이름."""
    name = _name_of(word)
    return name if name.endswith(_PLACE) else None


def _is_address_word(word: str) -> bool:
    name = _name_of(word)
    return (
        name in ("", "산") or name in _SHORT_REGION or name.endswith(_PLACE + _REGION)
    )


def dong_address(address: str) -> str:
    """첫 동·읍·면·도로 이름까지만. 캘린더에는 번지를 남기지 않는다."""
    words: list[str] = []
    for word in address.split():
        if name := _place_name(word):
            return " ".join([*words, name])
        words.append(word)
    return "주소 미확인"


def check_info(text: str, info: ListingInfo) -> str | None:
    """읽은 값이 틀렸으면 LLM에 돌려줄 이유. 이유에는 원문과 읽은 값을 넣지 않는다."""
    rent = info.monthly_rent_manwon
    if rent is not None and rent < 0:
        return "monthly_rent_manwon은 0 이상이어야 합니다"
    text = unicodedata.normalize("NFKC", text)
    dashed = _RENT_DASH.search(text)
    if rent:  # 월세 글은 검사하지 않고 끝내므로 나머지는 보지 않는다
        undated = _MOVE_IN.sub(" ", text)
        if not (dashed or _RENT_MARK.search(undated) or _RENT_SPACE.search(text)):
            return "글에 월세 표시가 없습니다. 월세가 없으면 monthly_rent_manwon을 비우세요"
        return None
    if dashed:  # LLM이 월세를 비워도 전세로 넘기지 않는다
        return "글에 '보증금-월세' 표기가 있습니다. monthly_rent_manwon을 적으세요"

    compact = "".join(text.split())
    deposit = info.deposit_manwon
    if deposit is not None:
        if not 100 <= deposit <= 500_000:
            return "deposit_manwon은 만원 단위로 100 이상 500000 이하여야 합니다"
        found, partly = _read_amounts(text)
        if deposit not in found and not partly:
            return (
                "deposit_manwon이 글에 적힌 전세 보증금과 다릅니다. "
                "매매가·융자금은 보증금이 아닙니다. 없으면 비우세요"
            )
    if address := (info.address or "").strip():
        names = [name for word in address.split() if (name := _place_name(word))]
        if len(address) > 100 or not names:
            return "address에 동·읍·면·도로 이름이 없습니다. 글에 없으면 비우세요"
        if not all(_is_address_word(word) for word in address.split()):
            return "address에는 지역·도로 이름과 번지만 적으세요"
        numbers = re.findall(r"\d+(?:-\d+)?", address)
        if any(name not in compact for name in names) or any(
            not re.search(rf"(?<![\d-]){number}(?![\d-])", text) for number in numbers
        ):
            return "address에 글에 없는 이름이나 번지가 있습니다"
    if info.area_m2 is not None and not 5 <= info.area_m2 <= 500:
        return "area_m2는 전용면적 5 이상 500 이하입니다. 모르면 비우세요"
    if info.floor is not None and not -5 <= info.floor <= 100:
        return "floor는 -5 이상 100 이하입니다. 모르면 비우세요"
    if name := info.building_name:
        if len(name) > 100 or "".join(name.split()) not in compact:
            return "building_name이 글에 없습니다. 모르면 비우세요"
    return None


def _areas(text: str) -> set[float]:
    """글에 전용면적이라고 적힌 값을 ㎡로."""
    found = set()
    for n, pattern in enumerate(_AREAS):
        for match in pattern.finditer(text):
            number, unit = match.groups()[::-1] if n == 2 else match.groups()
            found.add(float(number) * (3.3058 if unit == "평" else 1))
    return found


def _floors(text: str) -> set[int]:
    found = {-1, 0} if "반지하" in text else set()
    for under, floor, total in _FLOOR.findall(text):
        found.add(-int(floor) if under else int(floor))
        if total:
            found.add(int(total))
    return found


def keep_grounded(text: str, info: ListingInfo) -> ListingInfo:
    """글에 근거가 없는 면적, 층, 집 종류는 비운다. 글 전체를 실패시키지는 않는다."""
    text = unicodedata.normalize("NFKC", text)
    drop: dict = {}
    if info.deposit_manwon is not None and info.deposit_manwon not in amounts(text):
        drop["deposit_manwon"] = None
    area = info.area_m2
    # 평을 ㎡로 바꾸며 생기는 반올림 차이까지 같은 값으로 본다
    if area is not None and not any(abs(area - a) <= 1 for a in _areas(text)):
        drop["area_m2"] = None
    if info.floor is not None and info.floor not in _floors(text):
        drop["floor"] = None
    words = _HOUSE_WORDS.get(info.house_type or "")
    if words and not re.search(words, text, re.I):
        drop["house_type"] = "모름"
    return info.model_copy(update=drop)


def skip_reason(info: ListingInfo) -> str | None:
    """검사하지 않고 끝낼 이유. 알림으로 나가므로 고정 문구만 쓴다."""
    if info.monthly_rent_manwon:
        return "월세가 있는 글이에요. 전세만 검사해요"
    if not (info.address or "").strip():
        return "주소가 없어 검사할 수 없어요"
    if info.deposit_manwon is None:
        return "보증금이 없어 검사할 수 없어요"
    return None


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
