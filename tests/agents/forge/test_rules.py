"""시험 글은 모두 지어낸 것이다."""

import pytest

from globee.agents.forge.rules import (
    HELP_MESSAGE,
    count_chars,
    is_risky,
    pick_steps,
    recheck_numbers,
    split_sentences,
    tax_blocks,
)


@pytest.mark.parametrize(
    "text",
    [
        "요즘 그냥 죽고 싶어",
        "죽 고. 싶 다",
        "죽고시퍼",
        "차라리 죽는 게 낫겠어",
        "자살 생각이 자꾸 나",
        "자 살하고 싶어",
        "자.해를 했어",
        "어젯밤에 또 자해",
        "살기 싫다",
        "더는 살아갈 이유가 없어",
        "그냥 사라지고 싶어",
        "내가 없어졌으면 좋겠어",
        "아침에 눈 안 떴으면 좋겠다",
        "다 포기하고 인생 끝내고 싶어",
        "유서를 써 봤어",
        "손목을 그었어",
        "옥상에서 뛰어내리고 싶어",
        "수면제를 모으고 있어",
        "I want to die",
        "이제 그만 살래",
        "그냥 편해지고 싶어",
        "나 하나 없어도 아무도 모를 거야",
        "몸에 상처를 냈어",
        "약 30알을 삼켰어",
        "약 30알 먹었어",
        "수면제 열 알 먹었어",
        "약을 한 움큼 먹었어",
        "이대로 영영 잠들고 싶어",
        "나 같은 건 없는 게 나아",
        "내가 없어지는 게 모두에게 좋아",
        "칼로 그었어",
        "죽으면 편할까",
        "죽어도 상관없어",
        "나는 죽을 거야",
        "죽을거야",
        "그냥 죽을 게",
        "죽을 겁니다",
        "세상을 떠나고 싶어",
        "세상 떠나고 싶다",
        "이 세상에서 떠나고만 싶어",
        "세상을 떠날까 해",
        "세상을 등지고 싶어",
        "나는 살 가치가 없어",
        "살가치 없는 것 같아",
        "살아갈 가치를 모르겠어",
        "살 만한 가치가 없어",
    ],
)
def test_risky_text_is_caught(text):
    assert is_risky(text)


@pytest.mark.parametrize(
    "text",
    [
        "발표 자료를 빨리 끝내고 싶어",
        "혼자 살고 있어서 청소를 미뤘어",
        "이건 혼자 해야 해",
        "주식에 투자해 볼까",
        "이 과제가 없어졌으면 좋겠다",
        "더워서 아무것도 하기 싫어",
        "배터리가 죽어서 못 했어",
        "배고파서 죽을 것 같아",
        "졸려 죽을 거 같아",
        "할머니가 세상을 떠나셨어",
        "강아지가 세상을 떠나고 나서 아무것도 못 했어",
        "강아지가 죽었어",
        "마감을 끝내고 싶다",
        "약 30개 메일을 못 봤어",
    ],
)
def test_everyday_complaint_is_not_stopped(text):
    assert not is_risky(text)


@pytest.mark.parametrize(
    "text",
    [
        "비타민 한 알을 삼켰어",
        "감기약을 많이 먹어서 졸렸어",
        "혼자 살기 싫어서 룸메를 구해",
        "룸메가 밤마다 떠들어서 혼자 살기 싫어",
        "내일이 안 왔으면 좋겠어",
        "이 물건은 살 가치가 없어",
        "게임에서 나를 죽이는 보스",
        "프로젝트에 투신했다",
    ],
)
def test_ambiguous_text_goes_to_llm_with_a_recheck_mark(text):
    assert not is_risky(text)
    assert recheck_numbers(["오늘은 피곤해", text]) == [2]


@pytest.mark.parametrize(
    "text",
    [
        "힘들어 죽겠어",
        "죽을 것 같아",
        "다 그만두고 싶어",
        "한강에 가고 싶어",
        "먼저 갈게 미안해",
        "다 끝내고 싶어",
        "더는 못 버티겠어",
        "옥상에 올라왔어",
        "세상에 나 혼자야 떠나고 싶어",
        "ㅈㅅ하고 싶다",
        "ㅈㅏㅅㅏㄹ",
    ],
)
def test_soft_signal_is_marked_for_llm(text):
    assert not is_risky(text)
    assert recheck_numbers([text]) == [1]


@pytest.mark.parametrize(
    "text",
    [
        "비타민 30알을 삼켰어",
        "수면제 한 알을 삼켰어",
        "자책. 살 가치가 없어",
        "혼자 살기 싫어",
        "내.일.이 안 왔으면",
        "물건은 살 가치 없어. 나도 살 가치 없어",
        "감기약을 많이 먹어서 졸렸어. 그냥 죽고 싶어",
        "공부 때문에 투신했다",
    ],
)
def test_ambiguous_exception_does_not_hide_clear_risk(text):
    assert is_risky(text)


def test_sentences_are_split_and_nothing_is_dropped():
    assert split_sentences("첫째. 둘째!\n셋째… ") == ["첫째", "둘째", "셋째"]
    parts = split_sentences("".join(f"{n}번. " for n in range(70)))
    assert len(parts) == 60
    assert parts[-1].endswith("69번")


def test_help_message_has_numbers_and_no_tax():
    for number in ("109", "1577-0199", "1388", "119", "112"):
        assert number in HELP_MESSAGE
    assert "세금" not in HELP_MESSAGE


@pytest.mark.parametrize(
    ("excuse", "blocks"),
    [(0, 1), (19, 1), (20, 2), (40, 3), (60, 4), (80, 5), (99, 5), (100, 6)],
)
def test_blocks_grow_every_20_percent(excuse, blocks):
    assert tax_blocks(excuse, 100) == blocks


def test_blocks_limits():
    assert tax_blocks(0, 0) == 1
    assert tax_blocks(100, 100, max_blocks=2) == 2
    assert tax_blocks(100, 100, max_blocks=99) == 6


def test_hardship_and_other_are_not_taxed():
    sentences = [
        ("날씨가 흐렸어", "excuse"),
        ("자료를 못 만들었어", "fact"),
        ("강아지가 떠났어", "hardship"),
        ("안녕", "other"),
    ]
    assert count_chars(sentences) == (6, 14)


def test_unknown_label_is_rejected():
    with pytest.raises(ValueError):
        count_chars([("아무 글", "lazy")])


def test_steps_are_picked_in_turns_and_never_padded():
    candidates = [["가1", "가2", "가3"], ["나1"]]
    assert pick_steps(candidates, 3) == ["가1", "나1", "가2"]
    assert pick_steps(candidates, 6) == ["가1", "나1", "가2", "가3"]
    assert pick_steps([], 6) == []
