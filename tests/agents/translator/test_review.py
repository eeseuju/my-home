"""다듬기와 확인의 순환. LLM만 가짜다."""

import json

import pytest

from globee.adapters.llm import LLMBadAnswerError
from globee.agents.translator import rules
from globee.agents.translator.review import MAX_ROUNDS, NO_BREAK, review
from globee.agents.translator.schema import (
    Checked,
    Issue,
    IssueBatch,
    Pick,
    Polished,
    PolishedBatch,
    Problem,
    Segment,
    TranslatedSegment,
)
from globee.core.errors import RejectedError

RUNNABLE = "러너블을 결합해 정교한 AI 워크플로를 만들 수 있습니다."


class FakeLLM:
    """polished: 라운드마다 {id: 글}. wrong: 라운드마다 {id: 이유}. pick: 고를 줄."""

    def __init__(self, polished=(), wrong=(), pick=None, issues=None):
        self.polished, self.wrong = list(polished), list(wrong)
        self.pick, self.asked = pick or {}, []
        self.issues, self.noted = issues or {}, None
        self.broken = {}  # 형식 -> 몇 번째 부름부터 낼 오류

    def extract(self, instructions, text, schema, check=None):
        sent = json.loads(text)
        if schema in self.broken:
            left, error = self.broken[schema]
            if left == 0:
                raise error
            self.broken[schema] = (left - 1, error)
        if schema is IssueBatch:
            self.noted = sent
            found = [Issue(id=i, issue=what) for i, what in self.issues.items()]
            return IssueBatch(issues=found)
        if schema is PolishedBatch:
            self.asked.append({one["id"]: one["problem"] for one in sent["todo"]})
            now = {one["id"]: " ".join(one["lines"]) for one in sent["subtitles"]}
            now |= self.polished.pop(0) if self.polished else {}
            got = PolishedBatch(
                segments=[
                    Polished(id=one["id"], lines=[now[one["id"]]])
                    for one in sent["todo"]
                ]
            )
        else:
            wrong = self.wrong.pop(0) if self.wrong else {}
            picks = []
            for one in sent["options"]:
                found = {tuple(v): int(k) for k, v in one["options"].items()}
                wanted = self.pick.get(one["id"])
                picks.append(Pick(id=one["id"], option=found[wanted] if wanted else 0))
            got = Checked(
                problems=[Problem(id=i, reason=why) for i, why in wrong.items()],
                breaks=picks,
            )
        assert check(got) is None
        return got


def run(llm, *texts):
    segments = [
        Segment(id=i, start=i, end=i + 1, speaker=None, text="source", words=[])
        for i in range(1, len(texts) + 1)
    ]
    translated = {
        i: TranslatedSegment(id=i, text=text, note=None)
        for i, text in enumerate(texts, 1)
    }
    return review(llm, segments, translated, "ko", [], ["앞의 이슈"])


def test_every_break_offered_keeps_words_and_length():
    found = rules.breaks(RUNNABLE, "ko")
    assert ["러너블을 결합해", "정교한 AI 워크플로를 만들 수 있습니다."] in found
    for lines in found:
        assert " ".join(lines) == RUNNABLE
        assert max(map(len, lines)) <= 24
    lone = rules.breaks("이제 여러 메시지 유형을 살펴보겠습니다.", "ko")
    assert all(lines[0] != "이제" for lines in lone)


def test_only_what_fails_is_polished_again():
    good = ("러너블을 결합해", "정교한 AI 워크플로를 만들 수 있습니다.")
    llm = FakeLLM(
        polished=[{1: RUNNABLE, 2: "틀린 뜻"}, {2: "맞는 뜻"}],
        wrong=[{2: "뜻이 다릅니다"}],
        pick={1: good},
    )
    first, second = run(llm, RUNNABLE, "처음")
    assert tuple(first.lines) == good and first.issue is None
    assert second.lines == ["맞는 뜻"] and second.issue is None
    assert llm.asked == [{1: "", 2: ""}, {2: "뜻이 다릅니다"}]


def test_wrong_meaning_to_the_end_keeps_the_first_translation():
    llm = FakeLLM(polished=[{1: "틀림"}] * 9, wrong=[{1: "뜻이 다릅니다"}] * 9)
    [one] = run(llm, "처음 번역")
    assert one.lines == ["처음 번역"] and "뜻 확인" in one.issue
    assert len(llm.asked) == MAX_ROUNDS


def test_a_break_nowhere_good_asks_for_other_words():
    llm = FakeLLM(polished=[{}, {1: "러너블로 AI를 만듭니다."}])
    [one] = run(llm, RUNNABLE)
    assert llm.asked[1] == {1: NO_BREAK}
    assert one.lines == ["러너블로 AI를 만듭니다."] and one.issue is None


def test_too_long_text_is_reported():
    long = "아주 긴 번역문이 계속 이어집니다 " * 5
    [one] = run(FakeLLM(), long)
    assert one.issue == "한 줄이 너무 긺"
    assert " ".join(one.lines) == " ".join(long.split())


def test_issues_are_written_about_the_finished_text():
    llm = FakeLLM(
        polished=[{1: "다듬은 말"}], issues={1: '"말"이\n끊김', 9: "없는 번호"}
    )
    [one] = run(llm, "처음")
    assert one.issue == '"말"이 끊김'
    assert llm.noted["subtitles"][0]["text"] == "다듬은 말"
    assert llm.noted["noted"] == ["앞의 이슈"]


BAD = LLMBadAnswerError("형식이 틀림")


@pytest.mark.parametrize("schema", [PolishedBatch, Checked, IssueBatch])
def test_bad_answers_leave_the_first_translation_marked(schema):
    llm = FakeLLM()
    llm.broken = {schema: (0, BAD)}
    [one] = run(llm, "처음")
    assert (one.lines, one.issue) == (["처음"], "검토 요망")


def test_bad_answer_later_marks_only_what_had_not_passed():
    llm = FakeLLM(
        polished=[{1: "통과한 말", 2: "틀린 말"}],
        wrong=[{2: "뜻이 다릅니다"}],
        issues={2: "AI가 적은 이슈"},
    )
    llm.broken = {PolishedBatch: (1, BAD)}
    first, second = run(llm, "하나", "둘")
    assert (first.lines, first.issue) == (["통과한 말"], None)
    assert (second.lines, second.issue) == (["둘"], "검토 요망")


def test_running_out_of_quota_still_stops():
    llm = FakeLLM()
    llm.broken = {PolishedBatch: (0, RejectedError("LLM 한도가 소진되었습니다"))}
    with pytest.raises(RejectedError):
        run(llm, "처음")
