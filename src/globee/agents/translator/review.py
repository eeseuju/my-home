"""번역문을 자막답게 다듬는 순환. 다듬기 → 확인 → 통과하지 못한 것만 다시 다듬기.

줄 수와 길이는 코드가, 뜻은 LLM이 확인한다. 줄바꿈은 코드가 뽑은 자리에서 LLM이
고른다. MAX_ROUNDS번 안에 통과하지 못하면 가장 나은 것을 쓴다. 끝나면 완성된 자막을
원문과 견주어 사람이 확인할 점을 적는다.

LLM의 답이 끝내 형식에 맞지 않으면 의뢰를 멈추지 않는다. 그때까지 가장 나은 자막을
쓰고 "검토 요망"만 남긴다.
"""

import json
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from globee.adapters.llm import LLMBadAnswerError, LLMRefusedError
from globee.agents.translator import rules
from globee.agents.translator.schema import (
    CHECK,
    LANGUAGE_NAME,
    NOTE,
    POLISH,
    Checked,
    IssueBatch,
    Language,
    PolishedBatch,
    ReviewedSegment,
    Segment,
    TranslatedSegment,
)

MAX_ROUNDS = 3
ISSUE = 30  # 이슈 한 줄의 글자 수
# 통과하지 못한 것 중에서 고를 때의 벌점. 뜻이 틀린 것보다는 처음 번역이 낫다
MEANING, SHAPE, FIRST, BREAK = 100, 10, 20, 1
UNCHECKED = "검토 요망"
NO_ANSWER = (LLMBadAnswerError, LLMRefusedError)
NO_BREAK = "어디서 나눠도 뜻의 덩어리가 끊깁니다. 어순이나 말을 바꿔 주세요"


class State(TypedDict):
    lines: dict[int, list[str]]  # 지금의 자막
    todo: dict[int, str]  # 다듬을 번호 -> 지난번에 통과하지 못한 이유
    best: dict[int, tuple[int, list[str]]]  # 벌점이 가장 적은 것
    failed: dict[int, str]  # 통과하지 못한 번호 -> 짧은 이유
    round: int
    stopped: bool  # 답을 받지 못해 순환을 그만뒀다
    issues: dict[int, str]


def review(
    llm: Any,
    segments: list[Segment],
    translated: dict[int, TranslatedSegment],
    target: Language,
    before: list[list[str]],
    noted: list[str],
) -> list[ReviewedSegment]:
    """segments의 번역을 다듬는다. before는 바로 앞의 다듬은 자막, noted는 앞에서
    이미 적은 이슈다."""
    first = {s.id: rules.wrap(translated[s.id].text) for s in segments}
    state: State = {
        "lines": first,
        "todo": dict.fromkeys(first, ""),
        "best": {i: (FIRST, lines) for i, lines in first.items()},
        "failed": {},
        "round": 0,
        "stopped": False,
        "issues": {},
    }
    source = {s.id: s.text for s in segments}
    memos = {s.id: translated[s.id].note for s in segments}
    end = _build(llm, source, memos, target, before, noted).invoke(state)
    return [
        ReviewedSegment(id=i, lines=end["best"][i][1], issue=end["issues"].get(i))
        for i in source
    ]


def _build(
    llm: Any,
    source: dict[int, str],
    memos: dict[int, str | None],
    target: Language,
    before: list[list[str]],
    noted: list[str],
) -> Any:
    names = {
        "target": LANGUAGE_NAME[target],
        "line": rules.LINE[target],
        "most": rules.LINE_MOST[target],
        "length": ISSUE,
    }

    def shown(lines: dict[int, list[str]]) -> list[dict]:
        return [{"id": i, "source": source[i], "lines": lines[i]} for i in source]

    def stop(state: State) -> dict:
        unchecked = dict.fromkeys(state["todo"], UNCHECKED)
        return {"stopped": True, "failed": state["failed"] | unchecked}

    def polish(state: State) -> dict:
        todo = state["todo"]
        try:
            got = llm.extract(
                POLISH.format(**names),
                _json(
                    before=before,
                    subtitles=shown(state["lines"]),
                    todo=[{"id": i, "problem": why} for i, why in todo.items()],
                ),
                PolishedBatch,
                check=_same_ids(list(todo)),
            )
        except NO_ANSWER:
            return stop(state)
        fixed = {one.id: rules.tidy(one.lines, target) for one in got.segments}
        return {"lines": state["lines"] | fixed, "round": state["round"] + 1}

    def check(state: State) -> dict:
        lines, best = dict(state["lines"]), dict(state["best"])
        failed = dict(state["failed"])
        whole = {i: " ".join(lines[i]) for i in source}
        options = {
            i: found
            for i in state["todo"]
            if len(whole[i]) > rules.LINE[target]
            and (found := rules.breaks(whole[i], target))
        }
        try:
            got = llm.extract(
                CHECK.format(**names),
                _json(
                    subtitles=[
                        {"id": i, "source": source[i], "text": whole[i]} for i in source
                    ],
                    todo=list(state["todo"]),
                    options=[
                        {"id": i, "options": dict(enumerate(found, 1))}
                        for i, found in options.items()
                    ],
                ),
                Checked,
                check=_picks_from(options),
            )
        except NO_ANSWER:
            return stop(state)
        # 글자는 그대로라 고른 자리로 바로 나눈다
        cut = {pick.id for pick in got.breaks if pick.option == 0}
        for pick in got.breaks:
            found = options[pick.id]
            even = min(found, key=lambda pair: max(map(len, pair)))
            lines[pick.id] = found[pick.option - 1] if pick.option else even
        todo: dict[int, str] = {}
        for i in state["todo"]:
            shape = rules.check_lines(lines[i], target)
            wrong = [one.reason for one in got.problems if one.id == i]
            cost = (SHAPE if shape else 0) + (MEANING if wrong else 0)
            if shape:
                wrong.insert(0, shape)
            if i in cut:
                cost += BREAK
                wrong.append(NO_BREAK)
            if not cost:
                failed.pop(i, None)
            else:
                todo[i] = " / ".join(wrong)
            if cost < best[i][0]:
                best[i] = (cost, lines[i])
            if cost:
                failed[i] = _short(best[i][0])
        return {"lines": lines, "best": best, "todo": todo, "failed": failed}

    def note(state: State) -> dict:
        failed = state["failed"]
        try:
            got = llm.extract(
                NOTE.format(**names),
                _json(
                    subtitles=[
                        {
                            "id": i,
                            "source": source[i],
                            "text": " ".join(state["best"][i][1]),
                            "memo": memos[i],
                            "failed": failed.get(i),
                        }
                        for i in source
                    ],
                    noted=noted,
                ),
                IssueBatch,
            )
        except NO_ANSWER:
            return {"issues": dict.fromkeys(source, UNCHECKED) | failed}
        issues = dict(failed)  # LLM이 빠뜨려도 통과하지 못한 것은 꼭 알린다
        for one in got.issues:
            if failed.get(one.id) == UNCHECKED:
                continue
            if one.id in source and (text := rules.plain_issue(one.issue)):
                issues[one.id] = text
        return {"issues": issues}

    def after_polish(state: State) -> str:
        return "note" if state["stopped"] else "check"

    def after_check(state: State) -> str:
        if state["stopped"]:
            return "note"
        return "polish" if state["todo"] and state["round"] < MAX_ROUNDS else "note"

    graph = StateGraph(State)
    graph.add_node("polish", polish)
    graph.add_node("check", check)
    graph.add_node("note", note)
    graph.add_edge(START, "polish")
    graph.add_conditional_edges("polish", after_polish, ["check", "note"])
    graph.add_conditional_edges("check", after_check, ["polish", "note"])
    graph.add_edge("note", END)
    return graph.compile()


def _short(cost: int) -> str:
    """통과하지 못한 자막에 적을 말. cost는 쓰기로 한 자막의 벌점이다."""
    if cost == FIRST:
        return "처음 번역 그대로임, 뜻 확인"
    return "한 줄이 너무 긺" if cost >= SHAPE else "줄바꿈이 어색함"


def _same_ids(ids: list[int]) -> Callable[[PolishedBatch], str | None]:
    def check(got: PolishedBatch) -> str | None:
        if [one.id for one in got.segments] != ids:
            return f"id를 {ids} 순서 그대로 하나씩 돌려주세요."
        if any(not "".join(one.lines).strip() for one in got.segments):
            return "비어 있는 자막이 있습니다."
        return None

    return check


def _picks_from(
    options: dict[int, list[list[str]]],
) -> Callable[[Checked], str | None]:
    def check(got: Checked) -> str | None:
        if [one.id for one in got.breaks] != list(options):
            return f"breaks에 id를 {list(options)} 순서 그대로 하나씩 적어 주세요."
        if any(not 0 <= p.option <= len(options[p.id]) for p in got.breaks):
            return "breaks의 option은 받은 번호 중에서 골라 주세요."
        return None

    return check


def _json(**values: Any) -> str:
    return json.dumps(values, ensure_ascii=False)
