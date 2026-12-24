"""모자란 값을 묻는 규칙 (unit-guides.md U10-4의 표)."""

import pytest

from globee.agents.dog.asking import (
    area_candidates,
    next_field,
    parse_answer,
    question,
)
from globee.agents.dog.rules import amounts, keep_grounded
from globee.agents.dog.schema import ListingInfo

FULL = {
    "address": "OO동 123-4",
    "deposit_manwon": 29000,
    "house_type": "연립다세대",
    "area_m2": 49,
}


@pytest.mark.parametrize(
    ("text", "area"),
    [
        ("전용 49", 49),
        ("전용49", 49),
        ("전용면적 49", 49),
        ("전용면적: 49, 3층", 49),
        ("공급 60/전용 49", 49),
        ("전용 40", 40),
        ("전용 39.5", 39.5),
        ("전용 49제곱", 49),
        ("전용 49헤베", 49),
        ("전용 15평", 49.59),
    ],
)
def test_clear_area_is_read_without_llm(text, area):
    assert keep_grounded(text, ListingInfo()).area_m2 == area


@pytest.mark.parametrize(
    ("text", "choices"),
    [
        ("전용 15", ["15㎡", "15평"]),
        ("전용 25", ["25㎡", "25평"]),
        ("투룸 49㎡", ["49㎡"]),
        ("15평 원룸", ["15평"]),
        ("60/49㎡", ["60㎡", "49㎡"]),
        ("실평수 15평", ["15평"]),
        ("실면적 49", ["49㎡"]),
        ("투룸 49", []),  # 단위도 이름표도 없는 숫자는 직접 입력
        ("24평형", []),  # 평형은 보통 공급면적이다
        ("공급 84㎡", []),
        ("공급 60/49㎡", ["49㎡"]),
        ("전용률 75%, 전용 주차 2대", []),
    ],
)
def test_unclear_area_is_asked(text, choices):
    assert keep_grounded(text, ListingInfo()).area_m2 is None
    assert area_candidates(text) == choices
    asked = question("1:1", "area_m2", FULL, text)
    assert list(asked.options) == ([*choices, "모르겠어요"] if choices else [])
    assert choices or "모르겠어요" in asked.title


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({}, None),
        ({"deposit_manwon": None, "address": None}, "deposit_manwon"),
        ({"address": None, "house_type": "모름"}, "address"),
        ({"address": "OO동"}, "address"),
        ({"house_type": "모름", "area_m2": None}, "house_type"),
        ({"house_type": None}, "house_type"),
        ({"area_m2": None}, "area_m2"),
        ({"house_type": "단독다가구", "area_m2": None, "address": None}, None),
        ({"area_m2": None, "unknown": "address", "address": "OO동"}, None),
    ],
)
def test_asks_one_at_a_time_in_order(change, field):
    assert next_field(FULL | change) == field


@pytest.mark.parametrize(
    ("field", "answer", "value"),
    [
        ("deposit_manwon", "20000", 20000),
        ("deposit_manwon", "29,000", 29000),
        ("deposit_manwon", "2억 4,750만", 24750),
        ("deposit_manwon", "2억5천", 25000),
        ("deposit_manwon", "2억 500", 20500),
        ("address", "123-4", "OO동 123-4"),
        ("address", "산 12번지", "OO동 산 12번지"),
        ("address", "서울 마포구 성산동 1-2", "서울 마포구 성산동 1-2"),
        ("house_type", "빌라", "연립다세대"),
        ("house_type", "단독·다가구", "단독다가구"),
        ("area_m2", "49㎡", 49),
        ("area_m2", "49", 49),
        ("area_m2", "15평", 49.59),
        ("area_m2", "전용 33제곱", 33),
        ("area_m2", "모르겠어요", None),
        ("deposit_manwon", "모름", None),
    ],
)
def test_answer_is_read(field, answer, value):
    assert parse_answer(field, answer, {"address": "OO동"}) == value


@pytest.mark.parametrize(
    ("field", "answer"),
    [
        ("deposit_manwon", "이억"),
        ("deposit_manwon", "2억 50"),
        ("deposit_manwon", "2억 반"),
        ("deposit_manwon", "이억하고 4천"),
        ("deposit_manwon", "2억하고 4천"),
        ("deposit_manwon", "2억 조금 넘게"),
        ("deposit_manwon", "290000000"),  # 원 단위
        ("deposit_manwon", "1000/50"),
        ("deposit_manwon", "매매 3억"),
        ("deposit_manwon", "2억이나 3억"),
        ("address", "OO빌라"),
        ("address", "OO동"),
        ("address", "성산동 123-4 햇살빌 301호"),
        ("house_type", "주택"),
        ("house_type", "빌라나 아파트"),
        ("area_m2", "15"),  # ㎡인지 평인지 모른다
        ("area_m2", "3㎡"),
        ("area_m2", "900"),
        ("area_m2", "넓어요"),
    ],
)
def test_wrong_answer_is_refused_without_echo(field, answer):
    with pytest.raises(ValueError) as caught:
        parse_answer(field, answer, {"address": "OO동"})
    assert "햇살" not in str(caught.value)


def test_lot_alone_needs_a_known_name():
    with pytest.raises(ValueError, match="이름까지"):
        parse_answer("address", "123-4", {"address": None})


@pytest.mark.parametrize("text", ["전세 이억 4천", "전세이억 4천만원", "삼억 5000만"])
def test_half_korean_amount_is_not_read(text):
    assert amounts(text) == set()
