"""동네 시세 보기. 이미 신고된 매매·전세를 보여 주기만 한다. 판정에 쓰지 않는다."""

import re
import unicodedata
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime
from functools import cache
from pathlib import Path
from statistics import median

from sqlalchemy.orm import Session

from globee.adapters.public_data import PublicData
from globee.agents.dog.asking import HOUSE_LABELS
from globee.agents.dog.models import DogRentMonth, DogTradeMonth
from globee.agents.dog.rules import HOUSE_WORDS
from globee.agents.dog.trades import load_months
from globee.core.errors import InvalidInput

MONTHS = 12
# 전세가율을 내는 데 필요한 건물(번지) 수. 천호동·길동·화정동의 번지를 다시 뽑아 보면
# 가운데 값의 90% 범위 폭이 3곳이면 22~42%p, 5곳이면 18~35%p, 10곳이면 13~25%p였다
MINIMUM_LOTS = 10
AREA_GAP = 0.10  # 같은 건물이어도 면적이 이만큼 넘게 다른 집끼리는 견주지 않는다
RECENT = 5
KINDS = ("아파트", "연립다세대", "오피스텔")
NOTICES = [
    "지금 나온 매물이 아니라 이미 신고된 거래예요.",
    "전세는 새로 계약한 것만 셌어요(갱신, 구분 없음 제외). 매매는 해제와 직거래를 뺐어요.",
    "전세가율은 같은 건물의 비슷한 면적끼리 견준 대략의 값이에요. "
    "매매가 없는 건물(갓 지은 집 등)은 빠져요.",
]
# 법정동 목록(읍·면·동). 행정표준코드관리시스템(code.go.kr)의 '법정동코드 전체자료'에서
# 살아 있는 줄만 뽑았다. 행정구역이 바뀌면 다시 받아 만든다 (2026-12-24 받음)
_DONGS = Path(__file__).with_name("dongs.tsv")
_SHORT_SIDO = {
    "충북": "충청북도",
    "충남": "충청남도",
    "경북": "경상북도",
    "경남": "경상남도",
    "광주": "전남광주",
    "전남": "전남광주",
}


@cache
def _dongs() -> list[tuple[str, str, str]]:
    """(시군구 코드, 시도 시군구, 읍·면·동 이름)."""
    lines = _DONGS.read_text(encoding="utf-8").splitlines()
    return [
        (code, region, name) for code, region, name in (x.split("\t") for x in lines)
    ]


def find_dongs(text: str) -> tuple[list[tuple[str, str, str]], bool]:
    """(맞는 법정동들, 적은 이름 그대로 찾았는지). '강동구 천호동'처럼 앞에 지역을 붙일 수 있다."""
    *regions, name = unicodedata.normalize("NFKC", text).split() or [""]

    def matching(wanted: str) -> list[tuple[str, str, str]]:
        return [
            dong
            for dong in _dongs()
            if dong[2] == wanted
            and all(
                any(
                    part.startswith((word, _SHORT_SIDO.get(word, word)))
                    for part in dong[1].split()
                )
                for word in regions
            )
        ]

    if found := matching(name):
        return found, True
    # '천호1동', '상계6·7동' 같은 행정동 이름은 숫자를 떼어 후보로만 보여 준다
    plain = re.sub(r"(?<=[가-힣])\d[\d.·,]*(?=동$)", "", name)
    return (matching(plain), False) if plain != name else ([], False)


def _side(rows: list[dict], money: str) -> dict:
    """매매나 전세 한쪽의 요약."""
    newest = sorted(rows, key=lambda row: row["day"], reverse=True)[:RECENT]
    return {
        "count": len(rows),
        "per_m2": round(median(r[money] / r["area"] for r in rows), 1)
        if rows
        else None,
        "recent": [
            {
                "dong": r["dong"],
                "area": r["area"],
                "floor": r.get("floor"),  # 예전에 저장한 달에는 층이 없다
                "amount": r[money],
                "month": r["day"][:7],
            }
            for r in newest
        ],
    }


def _lot_ratios(sales: list[dict], jeonse: list[dict]) -> list[float]:
    """건물(번지)마다 전세가율(%). 섞인 집의 나이와 위치가 달라 생기는 차이를 없앤다."""
    sold: dict[tuple[str, str], list[dict]] = {}
    for t in sales:
        if t["jibun"]:
            sold.setdefault((t["dong"], t["jibun"]), []).append(t)
    ratios: dict[tuple[str, str], list[float]] = {}
    for r in jeonse:
        key = (r["dong"], r["jibun"])
        near = [
            t["price"] / t["area"]
            for t in sold.get(key, [])
            if abs(t["area"] - r["area"]) <= r["area"] * AREA_GAP + 1e-9
        ]
        if near:
            ratio = r["deposit"] / r["area"] * 100 / median(near)
            ratios.setdefault(key, []).append(ratio)
    return [median(found) for found in ratios.values()]


def market_view(
    query: dict[str, str],
    public: Callable[[], PublicData],
    db: Callable[[], AbstractContextManager[Session]],
    now: datetime,
) -> dict:
    text, wanted = query.get("dong", ""), query.get("house_type", "")
    if not (0 < len(text.strip()) <= 50 and 0 < len(wanted.strip()) <= 20):
        raise InvalidInput("동 이름과 집 종류를 적어 주세요")
    kinds = [k for k in KINDS if re.search(HOUSE_WORDS[k], wanted, re.I)]
    if len(kinds) != 1:
        raise InvalidInput("집 종류는 아파트, 빌라, 오피스텔 중 하나로 적어 주세요")
    [kind] = kinds
    found, exact = find_dongs(text)
    if not found:
        raise InvalidInput(
            "그 이름의 동·읍·면을 찾지 못했어요. 법정동 이름으로 적어 주세요"
        )
    if len(found) > 1 or not exact:  # 아무거나 고르지 않는다
        return {
            "status": "choose",
            "message": "어느 동인지 골라 주세요."
            if exact
            else "법정동 이름이 아니에요. 아래 동이 맞는지 골라 주세요.",
            "candidates": [f"{region} {name}" for _, region, name in found],
        }
    [(lawd_cd, region, name)] = found

    today = now.date()
    start = today.year * 12 + today.month - MONTHS
    first = date(start // 12, start % 12 + 1, 1)
    source = public()

    def load(model, fetch) -> list[dict]:
        rows = load_months(db, model, fetch, kind, lawd_cd, first, today, now)
        # 읍·면의 거래는 'OO읍 OO리'로 온다
        return [
            r for r in rows if r["dong"] == name or r["dong"].startswith(f"{name} ")
        ]

    # 직거래는 매물 판정(rules.comparables)처럼 뺀다. 가족 사이 거래는 시세와 다를 수 있다
    sales = [
        t
        for t in load(DogTradeMonth, source.trades)
        if not t["cancelled"] and not t["direct"]
    ]
    jeonse = [
        r
        for r in load(DogRentMonth, source.rents)
        if r["rent"] == 0 and r["kind"] == "신규"
    ]
    sale, lease = _side(sales, "price"), _side(jeonse, "deposit")
    lots = _lot_ratios(sales, jeonse)
    ratio = round(median(lots), 1) if len(lots) >= MINIMUM_LOTS else None
    return {
        "status": "ok",
        "dong": f"{region} {name}",
        "house_type": HOUSE_LABELS[kind],
        "period": f"{first:%Y-%m} ~ {today:%Y-%m}",
        "sale": sale,
        "jeonse": lease,
        "jeonse_ratio": ratio,
        "ratio_lots": len(lots),  # 견준 건물 수
        "ratio_text": f"자료 부족 (견줄 수 있는 건물 {len(lots)}곳)"
        if ratio is None
        else f"약 {ratio:.0f}% (건물 {len(lots)}곳 기준)",
        "notices": NOTICES,
    }
