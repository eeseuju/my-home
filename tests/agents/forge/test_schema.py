"""LLM 답 검사. 시험 글은 모두 지어낸 것이다."""

import pytest
from pydantic import ValidationError

from globee.agents.forge.schema import Extraction, clean_quip, make_check

TEXT = "어제 발표 자료를 못 만들었어. 날씨가 흐려서 그랬어."


def result(**changes) -> Extraction:
    base = {
        "risk": "none",
        "checked": [{"no": 2, "risk": False}],
        "labels": [{"no": 1, "kind": "fact"}, {"no": 2, "kind": "excuse"}],
        "keep": [],
        "problem": [],
        "try_next": [],
        "candidates": [{"steps": ["목차 세 줄 적기"]}],
        "quip": "날씨는 죄가 없어요",
        "other_globe": 0,
    }
    return Extraction.model_validate({**base, **changes})


def check(**changes) -> str | None:
    return make_check(TEXT, 2, [2])(result(**changes))


def test_good_answer_passes():
    assert check() is None


@pytest.mark.parametrize(
    "changes",
    [
        {"checked": []},
        {"labels": [{"no": 1, "kind": "fact"}]},
        {"labels": [{"no": 1, "kind": "fact"}] * 2},
        {"keep": ["가"] * 4},
        {"problem": ["가" * 81]},
        {"candidates": [{"steps": []}]},
        {"candidates": [{"steps": ["가" * 41]}]},
        {"candidates": [{"steps": ["010-1234-5678 전화"]}]},
        {"candidates": [{"steps": ["www.example.com 보기"]}]},
        {"candidates": [{"steps": ["발표 자료를 못 만들었어 정리"]}]},
    ],
)
def test_bad_answer_is_asked_again_without_quoting_text(changes):
    reason = check(**changes)
    assert reason
    assert "발표" not in reason


@pytest.mark.parametrize(
    "changes",
    [
        {"risk": "possible"},
        {"checked": [{"no": 2, "risk": True}]},
        {"keep": ["죽고 싶어"]},
        {"problem": ["자해하고 싶다"]},
        {"try_next": ["손목을 그어 보기"]},
        {"candidates": [{"steps": ["옥상에서 뛰어내리고 싶어"]}]},
    ],
)
def test_risk_stops_even_if_the_rest_is_wrong(changes):
    assert check(labels=[], **changes) is None


@pytest.mark.parametrize("missing", ["risk", "checked", "labels"])
def test_missing_judgement_is_not_safe(missing):
    data = result().model_dump()
    del data[missing]
    with pytest.raises(ValidationError):
        Extraction.model_validate(data)


def test_quip_is_dropped_when_it_breaks_the_rules():
    assert clean_quip(result()) == "날씨는 죄가 없어요"
    assert clean_quip(result(quip="참 게으르네요")) == ""
    assert clean_quip(result(quip="오늘은 소파가 이겼네요")) == ""
    assert clean_quip(result(quip="오늘은 소파가 이겼어요")) != ""
    assert clean_quip(result(labels=[{"no": 1, "kind": "fact"}])) == ""
    hardship = [{"no": 1, "kind": "hardship"}, {"no": 2, "kind": "excuse"}]
    assert clean_quip(result(labels=hardship)) == ""


@pytest.mark.parametrize(("length", "kept"), [(80, True), (81, False)])
def test_quip_length_limit(length, kept):
    assert bool(clean_quip(result(quip="가" * length))) is kept
