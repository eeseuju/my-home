"""모자란 값을 묻는 규칙. 무엇을 물을지, 질문 문구, 답 해석. DB를 모른다."""

import re
import unicodedata

from globee.agents.dog.rules import (
    AREA_UNIT,
    HOUSE_WORDS,
    PYEONG,
    UNITLESS_GUARD,
    address_error,
    amounts,
    is_rent_text,
    split_address,
)
from globee.core.contract import Question

DONT_KNOW = "모르겠어요"
_DONT_KNOW = {"모르겠어요", "모름", "몰라요"}
HOUSE_LABELS = {
    "아파트": "아파트",
    "연립다세대": "빌라",
    "오피스텔": "오피스텔",
    "단독다가구": "단독·다가구",
}
FIELD_LABELS = {
    "deposit_manwon": "보증금",
    "address": "주소",
    "house_type": "집 종류",
    "area_m2": "전용면적",
}
UNKNOWN_REASONS = {
    "address": "번지를 몰라 시세를 구하지 못했어요.",
    "house_type": "집 종류를 몰라 시세를 구하지 못했어요.",
    "area_m2": "전용면적을 몰라 시세를 구하지 못했어요.",
}
_NUMBER = r"(?<![\d.])(\d{1,3}(?:\.\d+)?)"
# '60/49㎡'의 앞 숫자도 후보다
_WITH_UNIT = re.compile(
    _NUMBER + r"(?:\s*/\s*(\d{1,3}(?:\.\d+)?))?\s*(" + AREA_UNIT + ")", re.I
)
_NO_UNIT = re.compile(
    r"(전용|실\s*평수|실\s*면적|면적)\s*(?:면적)?\s*[:=]?\s*(?:약\s*)?"
    + _NUMBER
    + UNITLESS_GUARD,
    re.I,
)
# 전용면적이 아닌 것이 분명한 숫자는 고르게 하지 않는다
_OTHER_AREA = re.compile(
    r"(?:공급|계약|대지|토지|발코니)\s*(?:면적)?\s*[:=]?\s*(?:약\s*)?$"
)


def next_field(info: dict) -> str | None:
    """다음에 물을 칸. 더 물어도 결과가 달라지지 않으면 None."""
    if info["deposit_manwon"] is None:
        return "deposit_manwon"
    if info.get("unknown") or info["house_type"] == "단독다가구":
        return None  # 어차피 ⚪이다
    if not info["address"] or split_address(info["address"]) is None:
        return "address"
    if info["house_type"] in (None, "모름"):
        return "house_type"
    if info["area_m2"] is None:
        return "area_m2"
    return None


def is_listing(info: dict, text: str) -> bool:
    """읽은 것이 하나도 없으면 매물 글이 아니다('급매 연락주세요')."""
    return bool(
        info["address"]
        or info["deposit_manwon"] is not None
        or info["area_m2"] is not None
        or info["house_type"] not in (None, "모름")
        or area_candidates(text)
    )


def area_candidates(text: str) -> list[str]:
    """글에서 전용면적일 수 있는 숫자. '49㎡', '15평' 모양으로."""
    text = unicodedata.normalize("NFKC", text)
    found: list[str] = []

    def add(number: str, pyeong: bool) -> None:
        label = f"{number}{'평' if pyeong else '㎡'}"
        size = float(number) * (PYEONG if pyeong else 1)
        if 5 <= size <= 500 and label not in found:
            found.append(label)

    for m in _WITH_UNIT.finditer(text):
        numbers = [n for n in (m[1], m[2]) if n]
        if _OTHER_AREA.search(text[: m.start()]):
            numbers = numbers[1:]  # '공급 60/49㎡'에서 공급에 붙은 것은 앞 숫자뿐이다
        for number in numbers:
            add(number, m[3] == "평")
    for m in _NO_UNIT.finditer(text):
        label, number = "".join(m[1].split()), m[2]
        if label == "실평수":
            add(number, True)
        else:
            add(number, False)
            if float(number) < 40 and "." not in number:  # ㎡인지 평인지 헷갈린다
                add(number, True)
    return found[:4]


def question(question_id: str, field: str, info: dict, text: str) -> Question:
    if field == "deposit_manwon":
        ask = "전세 보증금이 얼마인가요? (예: 2억 9천, 29000)"
    elif field == "address":
        ask = "번지나 도로명 주소를 알려 주세요 (예: 천호동 123-4)"
    elif field == "house_type":
        choices = [*HOUSE_LABELS.values(), DONT_KNOW]
        return Question(
            question_id,
            "어떤 집인가요?",
            options={choice: choice for choice in choices},
        )
    else:
        hint = " 평형은 보통 공급면적이에요." if "평형" in text else ""
        if found := area_candidates(text):
            choices = [*found, DONT_KNOW]
            return Question(
                question_id,
                f"글의 {', '.join(found)} 중에 전용면적이 있나요?"
                f" 다르면 직접 적어 주세요.{hint}",
                options={choice: choice for choice in choices},
            )
        ask = f"전용면적을 알려 주세요 (예: 49㎡, 15평).{hint}"
    return Question(question_id, f"{ask} 모르면 '{DONT_KNOW}'라고 적어 주세요")


def parse_answer(field: str, answer: str, info: dict) -> int | float | str | None:
    """답에서 읽은 값. 모른다고 했으면 None. 틀리면 ValueError(고정 문구)."""
    answer = unicodedata.normalize("NFKC", answer).strip()
    if "".join(answer.split()) in _DONT_KNOW:
        return None
    if field == "deposit_manwon":
        return _deposit(answer)
    if field == "address":
        return _address(answer, info["address"])
    if field == "house_type":
        kinds = [k for k, words in HOUSE_WORDS.items() if re.search(words, answer)]
        if len(kinds) != 1:
            raise ValueError("빌라, 아파트, 오피스텔, 단독·다가구 중에서 골라 주세요")
        return kinds[0]
    return _area(answer)


def _deposit(answer: str) -> int:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d{1,9}", answer):
        found = {int(answer.replace(",", ""))}
    else:
        found = set() if is_rent_text(answer) else amounts(answer)
    if len(found) != 1:
        raise ValueError("전세 보증금 하나만 숫자로 적어 주세요 (예: 2억 9천, 29000)")
    [value] = found
    if not 100 <= value <= 500_000:
        raise ValueError("보증금은 만원 단위로 100 이상 500000 이하입니다")
    return value


def _address(answer: str, known: str | None) -> str:
    if re.fullmatch(r"(?:산\s*)?\d+(?:-\d+)?\s*(?:번지)?", answer):
        if not known:
            raise ValueError("동이나 도로 이름까지 함께 적어 주세요")
        answer = f"{known} {answer}"
    if address_error(answer) or split_address(answer) is None:
        raise ValueError(
            "지역·도로 이름과 번지만 적어 주세요 (예: 천호동 123-4). 건물 이름은 빼 주세요"
        )
    return answer


def _area(answer: str) -> float:
    m = re.fullmatch(
        r"(?:전용\s*(?:면적)?\s*)?(?:약\s*)?(\d{1,3}(?:\.\d+)?)\s*(" + AREA_UNIT + ")?",
        answer,
        re.I,
    )
    if not m:
        raise ValueError("면적을 숫자로 적어 주세요 (예: 49㎡, 15평)")
    number, unit = m[1], m[2]
    if not unit and float(number) < 40 and "." not in number:
        raise ValueError("㎡인지 평인지 함께 적어 주세요 (예: 15평)")
    size = round(float(number) * (PYEONG if unit == "평" else 1), 2)
    if not 5 <= size <= 500:
        raise ValueError("전용면적은 5㎡ 이상 500㎡ 이하입니다")
    return size
