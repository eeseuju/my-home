from datetime import datetime

import pytest

from globee.agents.dog.rules import (
    CAUTION,
    CLEAR,
    DANGER,
    SEOUL,
    UNKNOWN,
    judge_ratio,
    listing_key,
    visit_time,
)


@pytest.mark.parametrize(
    ("deposit", "grade"),
    [(6999, CLEAR), (7000, CAUTION), (7999, CAUTION), (8000, DANGER)],
)
def test_grade_changes_exactly_at_the_line(deposit, grade):
    assert judge_ratio(deposit, [10000] * 3, same_lot=True)[0] == grade


def test_rounding_does_not_change_grade():
    assert judge_ratio(79999, [100000] * 3, same_lot=True) == (CAUTION, 80.0)


def test_unsure_is_never_clear():
    assert judge_ratio(1000, [10000] * 2, same_lot=True) == (UNKNOWN, None)
    assert judge_ratio(1000, [10000] * 3, same_lot=False)[0] == CAUTION


def test_one_strange_price_does_not_change_ratio():
    assert judge_ratio(9000, [10000, 10000, 90000], same_lot=True) == (DANGER, 90.0)


def test_spaces_do_not_make_new_listing():
    assert listing_key("전세 2억\n 투룸") == listing_key("전세2억 투룸")
    assert listing_key("전세 2억") != listing_key("전세 3억")


@pytest.mark.parametrize(
    ("now", "visit"),
    [
        ("2026-12-23T12:00", "2026-12-26T11:00"),  # 수요일 -> 이번 토요일
        ("2026-12-25T11:00", "2026-12-26T11:00"),  # 딱 24시간 뒤
        ("2026-12-25T11:01", "2027-01-02T11:00"),  # 24시간이 안 남으면 다음 주
        ("2026-12-26T09:00", "2027-01-02T11:00"),  # 토요일 당일 -> 다음 주
    ],
)
def test_default_visit_is_saturday(now, visit):
    at = datetime.fromisoformat(now).replace(tzinfo=SEOUL)
    expected = datetime.fromisoformat(visit).replace(tzinfo=SEOUL)
    assert visit_time(at, None) == expected
