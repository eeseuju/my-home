"""음식관광 DB의 식당을 고르는 규칙. DB, LLM, 외부 API를 모른다."""

import math
import re
from collections import defaultdict
from statistics import median
from typing import Any
from urllib.parse import quote

RADIUS_M = 700  # 역에서 걸어서 10분쯤
MAX_MENUS = 30
PRICES = range(1_000, 1_000_001)  # 1원, 120만원처럼 잘못 적힌 값을 뺀다
MAIN_PRICE = 5_000  # 이보다 싼 것은 음료나 추가 메뉴로 본다
# 약속의 "식사"로 권하지 않는 업태
NOT_MEAL = re.compile(
    r"커피|다방|편의점|제과점|아이스크림|백화점|푸드트럭|휴게음식점|패스트푸드|철도역"
)
# 업태가 비어 있거나 틀린 곳이 많아 이름도 본다
NOT_MEAL_NAME = re.compile(
    r"커피|카페|coffee|cafe|도넛|베이커리|빙수|버블티|배스킨|롯데리아|맥도날드|버거킹"
    r"|스타벅스|투썸|이디야|파리바게|뚜레쥬르|도시락",
    re.IGNORECASE,
)
MEAL_PRICE = 6_000  # 대표 가격이 이보다 싸면 음료나 간식 가게로 본다
# 서울 자료만 있다. "부산 중구"를 서울 중구로 찾지 않는다
OTHER_CITY = re.compile(
    r"부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|충청|전북|전남|전라"
    r"|경북|경남|경상|제주|수원|성남|판교|분당|일산|고양"
)
TOO_WIDE = {"서울", "서울시", "서울특별시"}
Point = tuple[float, float]


def build(
    restaurants: list[dict], hours: list[dict], menus: list[dict]
) -> tuple[list[dict], list[dict]]:
    """받은 자료 -> (가격이 있는 식당, 역과 명소)."""
    menus_of: dict[Any, dict[str, int]] = defaultdict(dict)
    for menu in menus:
        name, price = _text(menu.get("MENU_NM"), 60), menu.get("MENU_PRICE")
        if name and isinstance(price, int) and price in PRICES:
            menus_of[menu.get("RSTR_ID")].setdefault(name, price)
    hours_of, landmarks = {}, {}
    for row in hours:
        rest = _text(row.get("RESTDY_INFO_CN"), 100)
        parts = [_text(row.get("BSNS_TM_CN"), 200), f"휴무 {rest}" if rest else ""]
        hours_of[row.get("RSTR_ID")] = " / ".join(p for p in parts if p)
        name = _text(row.get("CRCMF_LDMARK_NM"), 60)
        at = _point(row.get("CRCMF_LDMARK_LA"), row.get("CRCMF_LDMARK_LO"))
        if name and at:
            landmarks[name] = {"name": name, "lat": at[0], "lon": at[1]}
    places = {}
    for row in restaurants:
        key, name = row.get("RSTR_ID"), _text(row.get("RSTR_NM"), 100)
        road = _text(row.get("RSTR_RDNMADR"), 200)
        lot = _text(row.get("RSTR_LNNO_ADRES"), 200)
        at = _point(row.get("RSTR_LA"), row.get("RSTR_LO"))
        if not (isinstance(key, int) and name and at and (road or lot)):
            continue
        if not (found := menus_of.get(key)):
            continue
        places[key] = {
            "id": key,
            "name": name,
            "address": road or lot,
            "lot_address": lot,
            "lat": at[0],
            "lon": at[1],
            "category": _text(row.get("BSNS_STATM_BZCND_NM"), 50),
            "hours": hours_of.get(key, ""),
            "menus": [{"name": n, "price": p} for n, p in found.items()][:MAX_MENUS],
            "price_won": typical_price(list(found.values())),
        }
    return list(places.values()), list(landmarks.values())


def typical_price(prices: list[int]) -> int:
    """한 사람이 쓸 돈의 어림값. 음료 같은 싼 메뉴는 빼고 가운데 값을 쓴다."""
    return int(median([p for p in prices if p >= MAIN_PRICE] or prices))


def area_terms(area: str) -> list[str]:
    """'서울 을지로 근처' -> ['을지로']. 뒤에 적은 말이 더 좁은 곳이라 먼저 찾는다."""
    if OTHER_CITY.search(area):
        return []
    terms: list[str] = []
    for word in reversed(re.split(r"[\s,/·]+", area)):
        word = re.sub(r"(근처|주변|부근|일대|쪽)$", "", word)
        for term in (word, word.removesuffix("역")):
            if len(term) >= 2 and term not in TOO_WIDE and term not in terms:
                terms.append(term)
    return terms


def distance_m(a: Point, b: Point) -> float:
    """두 좌표 사이의 거리. 서울 안에서는 평면으로 봐도 충분하다."""
    north = (a[0] - b[0]) * 111_000
    east = (a[1] - b[1]) * 111_000 * math.cos(math.radians(a[0]))
    return math.hypot(north, east)


def is_meal(name: str, category: str, price_won: int) -> bool:
    return (
        price_won >= MEAL_PRICE
        and not NOT_MEAL.search(category)
        and not NOT_MEAL_NAME.search(name)
    )


def menu_line(menus: list[dict], budget: int | None) -> str:
    """예산 안의 메뉴를 비싼 것부터 셋. 비싼 쪽이 음료보다 식사일 때가 많다."""
    within = [m for m in menus if budget is None or m["price"] <= budget]
    top = sorted(within, key=lambda m: -m["price"])[:3]
    return ", ".join(f"{m['name']} {m['price']:,}원" for m in top)


def map_link(name: str, address: str) -> str:
    """지금도 영업하는지 볼 수 있는 카카오맵 검색 주소. API가 아니라 링크다."""
    gu = next((w for w in address.split() if w.endswith("구")), "")
    return f"https://map.kakao.com/link/search/{quote(f'{gu} {name}'.strip(), safe='')}"


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if value else ""


def _point(lat: Any, lon: Any) -> Point | None:
    """서울 근처의 좌표만 쓴다."""
    try:
        at = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return at if 37.3 < at[0] < 37.8 and 126.6 < at[1] < 127.3 else None
