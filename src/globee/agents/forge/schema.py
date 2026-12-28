"""LLM에게 받는 답의 모양과 검사. 검사 이유에는 글 내용을 넣지 않는다."""

import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from globee.agents.forge.rules import is_risky

# 모든 칸에 기본값을 두지 않는다. 답이 빠지면 "안전"이 아니라 검사 실패다.


class Checked(BaseModel):
    no: int
    risk: bool


class Label(BaseModel):
    no: int
    kind: Literal["fact", "emotion", "excuse", "hardship", "other"]


class Candidate(BaseModel):
    steps: list[str]


class Extraction(BaseModel):
    risk: Literal["none", "possible"]
    checked: list[Checked]
    labels: list[Label]
    keep: list[str]
    problem: list[str]
    try_next: list[str]
    candidates: list[Candidate]
    quip: str
    other_globe: int  # 다른 글로브 이야기면 그 번호, 아니면 0


# URL, 이메일, 전화번호 모양
_CONTACT = re.compile(r"https?://|www\.|\S@\S|\d{2,4}[-\s.]?\d{3,4}[-\s.]?\d{4}")
_BANNED = re.compile("게으르|게으른|게을러|한심|의지박약|의지가 약|못난|바보|쓰레기")
_COPY = 10  # 원문과 이만큼 그대로 겹치면 할 일 제목으로 쓰지 않는다


def is_unsafe(result: Extraction) -> bool:
    # LLM이 안전하다고 해도 LLM이 쓴 말에 분명한 위험 표현이 있으면 멈춘다
    written = [*result.keep, *result.problem, *result.try_next]
    written += [step for candidate in result.candidates for step in candidate.steps]
    return (
        result.risk == "possible"
        or any(item.risk for item in result.checked)
        or any(map(is_risky, written))
    )


def clean_quip(result: Extraction) -> str:
    """한마디가 규칙에 안 맞으면 버린다. 빈 값이면 화면이 기본 문구를 쓴다."""
    kinds = {label.kind for label in result.labels}
    quip = result.quip.strip()
    if "excuse" not in kinds or "hardship" in kinds or len(quip) > 80:
        return ""
    if "네요" in quip:  # 쓰지 않기로 한 말투
        return ""
    return "" if _BANNED.search(quip) or is_risky(quip) else quip


def make_check(
    text: str, count: int, recheck: list[int], globes: int = 0
) -> Callable[[Extraction], str | None]:
    """어댑터가 부르는 검사. 통과하면 None, 아니면 다시 시킬 이유."""
    source = "".join(text.split())

    def check(result: Extraction) -> str | None:
        if is_unsafe(result):  # 위험하다면 나머지가 틀려도 바로 멈춘다
            return None
        if not 0 <= result.other_globe <= globes:
            return "other_globe는 globes의 번호이거나 0입니다."
        if not set(recheck) <= {item.no for item in result.checked}:
            return "recheck에 있는 번호마다 checked에 답해 주세요."
        if sorted(label.no for label in result.labels) != list(range(1, count + 1)):
            return "모든 문장 번호에 이름표를 빠짐없이 한 번씩 붙여 주세요."
        for items in (result.keep, result.problem, result.try_next):
            if len(items) > 3 or not all(0 < len(item) <= 80 for item in items):
                return "keep, problem, try_next는 각각 3개 이하, 80자 이하입니다."
        if len(result.candidates) > 3:
            return "할 일 후보는 3개 이하입니다."
        for candidate in result.candidates:
            steps = candidate.steps
            if not 1 <= len(steps) <= 6 or not all(
                0 < len(s.strip()) <= 40 for s in steps
            ):
                return "후보마다 단계는 1~6개, 단계마다 40자 이하입니다."
            for step in steps:
                if _CONTACT.search(step):
                    return "단계에 주소, 이메일, 전화번호를 넣지 마세요."
                short = "".join(step.split())
                if any(
                    short[i : i + _COPY] in source
                    for i in range(len(short) - _COPY + 1)
                ):
                    return "단계에 원문 문장을 옮기지 말고 새로 짧게 써 주세요."
        return None

    return check
