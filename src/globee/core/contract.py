"""모든 에이전트가 지키는 약속."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

_HHMM = r"([01]\d|2[0-3]):[0-5]\d"


class AgentConfig(BaseModel):
    """모든 에이전트 설정의 공통 칸. config_model이 물려받는다."""

    # 에이전트가 코드에 적은 기본값도 검사한다. 안 그러면 틀린 기본값이 그대로 쓰인다
    model_config = ConfigDict(validate_default=True)

    # 알림을 보내지 않는 시간(서울 시각). 비우면 방해 금지가 없다
    quiet_hours: str = "23:00-08:00"

    # Field(pattern=)은 자식이 기본값을 바꿔 다시 선언하면 사라진다
    @field_validator("quiet_hours")
    @classmethod
    def _check_quiet_hours(cls, value: str) -> str:
        if value and not re.fullmatch(f"{_HHMM}-{_HHMM}", value):
            raise ValueError("quiet_hours는 HH:MM-HH:MM 모양이거나 비어 있어야 합니다")
        return value


@dataclass
class Action:
    """외부 쓰기 하나. 승인 후에만 실행되고, 실패하면 역순으로 되돌린다."""

    name: str  # "calendar.create_event"
    do: Callable[[dict, str], str]  # (입력, 표식) -> external_id. 표식을 함께 남긴다
    undo: Callable[[str], object]  # external_id로 되돌리기. 돌려준 값은 쓰지 않는다
    verify: Callable[[str], bool]  # 지금 외부에 있는지 다시 조회
    find_existing: Callable[[str], str | None]  # 표식 -> external_id. 읽기만 한다


@dataclass
class Step:
    """실행할 Action 한 번. 예를 들어, 할 일 3개를 만들면 Step도 3개다."""

    action: str  # Action의 name
    input: dict
    item: str = ""  # 같은 Action을 여러 번 할 때 구분값


@dataclass
class ApprovalCard:
    """승인 화면에 보여 줄 내용."""

    title: str
    summary: list[str]  # 판단 근거 2~3줄
    planned: list[str]  # 승인하면 생길 일
    approve_label: str = "진행"
    reject_label: str = "멈춤"
    choices: list[str] = field(default_factory=list)  # 비어 있으면 승인·거절만


@dataclass
class Question:
    """승인 전에 사용자에게 묻는 것. 답은 trigger와 같은 곳(accept)로 들어온다.

    답의 모양: {"question": id, "answer": 고른 값, "fields": {...}, "picks": [...]}
    """

    id: str  # 같은 질문이면 같은 값. 단계가 바뀌거나 다시 물으면 달라져야 한다
    title: str
    lines: list[str] = field(default_factory=list)
    options: dict[str, str] = field(default_factory=dict)  # 답으로 올 값 -> 버튼 글자
    fields: dict[str, str] = field(default_factory=dict)  # 직접 적을 칸 이름 -> 설명
    picks: list[str] = field(default_factory=list)  # 여러 개 고를 수 있는 목록


@dataclass
class Record:
    """지난 결과를 다시 보는 기록 카드."""

    id: str  # 에이전트 안에서 하나뿐인 값
    title: str
    summary: str
    status: str  # 짧은 표시 글자
    at: AwareDatetime  # 시간대가 있는 datetime
    items: list[str] = field(default_factory=list)  # 자세한 줄
    link: str | None = None  # http나 https 주소만


@dataclass
class HandoffTarget:
    """글을 넘길 수 있는 다른 글로브."""

    id: str  # 글로브 번호. handoff에 그대로 넣는다
    name: str  # 글로브 이름. 같은 이름이 있을 수 있다


@dataclass
class Handoff:
    """넘긴 결과. 이 값을 받았으면 받는 쪽에 접수된 것이다."""

    accepted_id: str  # 받는 쪽 accept가 돌려준 값
    # 접수한 뒤 바로 돌린 실행이 실패했다. run_on_accept가 거짓이면 아직 안 돌려 False다
    run_failed: bool


def _not_accepting(*args: Any) -> Any:
    raise RuntimeError("접수(accept) 안에서만 넘길 수 있습니다")


def _not_running(*args: Any) -> Any:
    raise RuntimeError("실행 중인 그래프 안에서만 쓸 수 있습니다")


@dataclass
class PlatformContext:
    """core가 에이전트에게 건네는 것. 알림 기능은 향후 추가."""

    workspace_id: str
    installation_id: str
    # config_model로 검증을 마친 값. 승인을 기다리는 동안 바뀔 수 있으니,
    # 승인 뒤에 쓸 값은 승인 전에 그래프 상태에 적어 둔다
    config: Any
    # 승인 카드를 보여 주고 멈춘다. 승인되면 고른 값(choice)을 돌려준다
    request_approval: Callable[[ApprovalCard], str | None] = _not_running
    # 승인된 Step을 순서대로 실행하고 external_id를 돌려준다
    execute: Callable[[list[Step]], dict[str, str]] = _not_running
    # 넘길 수 있는 곳: 같은 주인의 다른 글로브 중 같은 에이전트가 켜진 곳. 읽기만 한다
    handoff_targets: Callable[[], list[HandoffTarget]] = list
    # handoff(글로브 번호, payload): 그 글로브에 새로 접수한다. 실행과 승인은 거기서 받는다.
    # 사용자가 확인한 답을 처리하는 accept 안에서만 쓸 수 있다. 넘겨받는 accept에서는
    # 쓸 수 없다. 내 DB 트랜잭션 밖에서 부르고, Handoff를 받은 뒤에만 원래 글을 지운다.
    # HandoffRefused(확실히 접수 안 됨), HandoffUnknown(모름)이면 지우지 않는다
    handoff: Callable[[str, dict], Handoff] = _not_accepting


@runtime_checkable
class Agent(Protocol):
    name: str  # 스코프 (e.g."dog")
    title: str  # 스코프 타이틀 (e.g."전세사기탐지")
    # cron(서울 시각). 정기 실행이 없으면 None. 요일은 숫자 대신 mon, sun처럼 적는다
    schedule: str | None
    run_on_accept: bool  # 접수하면 바로 실행할지
    config_model: type[BaseModel]  # 글로브마다 다르게 줄 설정
    # 선택: 중간에 물을 것이 있으면 `questions(self, ctx) -> list[Question]`을 적는다.
    # 읽기만 한다. 답은 {"question": ..., "answer": ...}로 accept에 온다.
    # accept는 지금 묻고 있는 id의 답만 받고, 아니면 InvalidInput을 낸다
    # 선택: 지난 결과를 보여 주려면 `records(self, ctx) -> list[Record]`를 적는다.
    # 읽기만 한다. 최신순으로 최대 50개를 돌려준다. 꺼진 설치에서도 부른다.
    # 보여 주면 안 되는 값(번지, 원문 등)은 에이전트가 빼고 준다
    # 선택: 저장해 둔 것이나 조회 결과를 화면에 열어 주려면
    # `view(self, ctx, query: dict[str, str]) -> dict`를 적는다. 읽기만 하고 실행을 만들지
    # 않는다. 꺼진 설치에서도 부른다. JSON으로 바꿀 수 있는 값만 돌려준다(날짜는 글자로).
    # query는 검사하고 틀리면 InvalidInput. 그 문구는 화면에 나가니 받은 값을 넣지 않는다
    # 다른 글로브로 넘기기: questions에서 ctx.handoff_targets()로 고를 곳을 묻고(이름이
    # 겹치면 구별해서 보여 준다), accept에서 답을 받아 ctx.handoff(...)를 부른다.
    # 받는 쪽 accept는 같은 글이 두 번 와도 한 번만 접수하고, InvalidInput은 저장 전에만
    # 낸다. 넘겨받은 글을 다시 넘기자고 제안하지 않는 것은 에이전트가 맡는다
    # 선택: 알림 문구를 바꾸려면 `notices: dict[RunStatus, str]`을 적는다.
    # ""이면 그 상태는 알리지 않는다(MANUAL_REQUIRED는 끌 수 없다). 안 적은 상태는
    # core의 기본 문구를 쓴다. 코드에 적은 고정 글만 넣는다

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        """입력을 검증해 저장하고 접수 ID를 돌려준다. 잘못되면 InvalidInput."""
        ...

    def collect(self, ctx: PlatformContext) -> list[dict]:
        """새로 처리할 대상을 모은다.

        사용자가 실패한 일을 다시 시키면 attempt를 2, 3...으로 넣는다. 없으면 1이다.
        """
        ...

    def business_key(self, item: dict) -> str:
        """같은 일을 두 번 하지 않게 구분하는 키."""
        ...

    def build_graph(self, ctx: PlatformContext) -> Any:
        """LangGraph StateGraph를 만든다.

        승인 없이 끝낼 때 상태에 skip_reason을 넣으면 그 이유를 Discord로 알린다.
        코드에 적어 둔 문구만 넣는다. 사용자가 쓴 글, 주소, LLM의 답은 넣지 않는다.
        """
        ...

    def approval_card(self, state: Any) -> ApprovalCard: ...

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        """허용된 외부 쓰기 목록. 키는 Action의 name과 같다."""
        ...
