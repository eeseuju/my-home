"""전세사기 탐지견. 매물을 판정하고, 승인되면 집보기 일정을 만든다."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.google_calendar import GoogleCalendar, open_calendar
from globee.agents.dog.models import DogListing
from globee.agents.dog.rules import SEOUL, judge_ratio, listing_key, visit_time
from globee.core.contract import (
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Step,
)
from globee.core.db import transaction
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError
from globee.core.models import Run
from globee.core.states import RunStatus

# shortcut: 어떤 글을 넣어도 이 가상 매물로 판정한다. U10(글 읽기), U11(실거래가)에서 바꾼다
SAMPLE: dict[str, Any] = {
    "place": "OO동 OO빌라",
    "deposit": 29000,  # 만원
    "prices": [30500, 31000, 31000, 32000],  # 같은 지번의 매매 거래, 만원
}

_THIS_ATTEMPT = (  # 매물의 이번 시도로 만든 실행
    Run.installation_id == DogListing.installation_id,
    Run.business_key == DogListing.business_key,
    Run.attempt == DogListing.attempt,
)


class DogConfig(AgentConfig):
    danger_ratio_pct: int = Field(default=80, ge=60, le=80)  # 더 엄격하게만
    caution_ratio_pct: int = Field(default=70, ge=50, le=70)
    min_comparables: int = Field(default=3, ge=3, le=10)
    visit_minutes: int = Field(default=60, ge=30, le=180)

    @model_validator(mode="after")
    def _caution_comes_first(self) -> "DogConfig":
        if self.caution_ratio_pct >= self.danger_ratio_pct:
            raise ValueError("주의 기준은 위험 기준보다 낮아야 합니다")
        return self


class DogState(TypedDict, total=False):
    item: dict  # collect가 돌려준 매물 하나. 원문은 넣지 않는다
    grade: str
    ratio: float | None
    start: str
    end: str
    # 방문 시간에 다른 일정이 있는지. 확인하지 못했으면 None.
    # 이 칸이 생기기 전에 멈춘 실행에는 값이 없어서 get으로 읽는다
    overlap: bool | None


class DogAgent:
    name = "dog"
    title = "전세사기탐지"
    schedule: str | None = "*/5 * * * *"
    run_on_accept = False  # 접수만 하고, 실행은 5분 스케줄이 한다
    config_model: type[BaseModel] = DogConfig

    def __init__(
        self,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
    ) -> None:
        self.calendar = calendar
        self.db = db

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 5000:
            raise InvalidInput("매물 글은 1자 이상 5,000자 이하로 넣어 주세요")
        visit_at = _read_visit(payload.get("visit_at"))

        key = {
            "installation_id": UUID(ctx.installation_id),
            "business_key": listing_key(text),
        }
        with self.db() as session:
            session.execute(
                insert(DogListing)
                .values(**key, raw_text=text, visit_at=visit_at)
                .on_conflict_do_nothing(index_elements=list(key))
            )
            # 가장 최근 실행이 실패했을 때만 다시 실행한다. 거절이나 성공은 그대로 둔다.
            # "다시 실행" 버튼으로 만든 실행도 있어 번호는 최근 실행 다음으로 정한다
            latest = session.execute(
                select(Run.attempt, Run.status)
                .filter_by(**key)
                .order_by(Run.attempt.desc())
                .limit(1)
            ).first()
            if latest and latest.status == RunStatus.FAILED:
                session.execute(
                    update(DogListing)
                    .filter_by(**key)
                    .where(DogListing.attempt <= latest.attempt)
                    .values(attempt=latest.attempt + 1, visit_at=visit_at)
                    .execution_options(synchronize_session=False)
                )
            listing_id = session.scalar(select(DogListing.id).filter_by(**key))
        return str(listing_id)

    def collect(self, ctx: PlatformContext) -> list[dict]:
        already_run = select(Run.id).where(*_THIS_ATTEMPT)
        with self.db() as session:
            rows = session.execute(
                select(DogListing.business_key, DogListing.visit_at, DogListing.attempt)
                .where(
                    DogListing.installation_id == UUID(ctx.installation_id),
                    ~already_run.exists(),
                )
                .order_by(DogListing.created_at)
            ).all()
        return [
            {
                "business_key": row.business_key,
                "visit_at": row.visit_at and row.visit_at.isoformat(),
                "attempt": row.attempt,
            }
            for row in rows
        ]

    def business_key(self, item: dict) -> str:
        return item["business_key"]

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        config: DogConfig = ctx.config

        def judge(state: DogState) -> dict:
            wanted = state["item"]["visit_at"]
            start = visit_time(
                datetime.now(SEOUL), datetime.fromisoformat(wanted) if wanted else None
            )
            if start <= datetime.now(SEOUL):
                raise RejectedError("방문 시각이 이미 지났습니다")
            grade, ratio = judge_ratio(
                SAMPLE["deposit"],
                SAMPLE["prices"],
                same_lot=True,
                danger=config.danger_ratio_pct,
                caution=config.caution_ratio_pct,
                minimum=config.min_comparables,
            )
            end = start + timedelta(minutes=config.visit_minutes)
            try:
                overlap = bool(self.calendar().busy(start, end))
            except LookupUnavailable:  # 판정은 보여 준다. 만들기 직전에 다시 확인한다
                overlap = None
            return {
                "grade": grade,
                "ratio": ratio,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "overlap": overlap,
            }

        def approval(state: DogState) -> dict:
            # 재개하면 이 노드는 처음부터 다시 돈다. 여기서 외부에 쓰지 않는다
            ctx.request_approval(self.approval_card(state))
            return {}

        def apply(state: DogState) -> dict:
            if datetime.fromisoformat(state["start"]) <= datetime.now(SEOUL):
                raise RejectedError("방문 시각이 이미 지났습니다")
            event = {
                "title": f"[전세] {state['grade']} {SAMPLE['place']} 집보기",
                "start": state["start"],
                "end": state["end"],
                "description": "\n".join(self.approval_card(state).summary),
                # 카드에서 경고를 보고 승인했을 때만 겹쳐서 만든다
                "allow_overlap": bool(state.get("overlap")),
            }
            ctx.execute([Step("calendar.create_event", event)])
            return {}

        graph = StateGraph(DogState)
        graph.add_node("judge", judge)
        graph.add_node("approval", approval)
        graph.add_node("apply", apply)
        graph.add_edge(START, "judge")
        graph.add_edge("judge", "approval")
        graph.add_edge("approval", "apply")
        graph.add_edge("apply", END)
        return graph

    def approval_card(self, state: DogState) -> ApprovalCard:
        start = datetime.fromisoformat(state["start"])
        planned = [f"캘린더 집보기 일정: {start:%Y-%m-%d %H:%M}"]
        if state.get("overlap"):
            planned.append("⚠️ 이 시간에 다른 일정이 있어요. 승인하면 겹쳐서 넣어요")
        elif state.get("overlap") is None:
            planned.append("이 시간에 다른 일정이 있는지 확인하지 못했어요")
        ratio = "계산할 수 없음" if state["ratio"] is None else f"{state['ratio']}%"
        return ApprovalCard(
            title=f"{state['grade']} · {SAMPLE['place']}"
            f" · 전세 {SAMPLE['deposit']:,}만 원",
            summary=[
                "연습용 가상 자료로 판정했어요. 넣은 글의 결과가 아니에요",
                f"전세가율 {ratio} (비교 거래 {len(SAMPLE['prices'])}건)",
                "참고용이며 법률 판단이 아니에요",
            ],
            planned=planned,
            approve_label="그래도 보러 간다",
            reject_label="여기서 멈춘다",
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        action = self.calendar().create_event_action()
        return {action.name: action}


def _read_visit(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        visit = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise InvalidInput("방문 시각 형식이 올바르지 않습니다") from None
    if visit.tzinfo is None:
        visit = visit.replace(tzinfo=SEOUL)
    if visit <= datetime.now(SEOUL):
        raise InvalidInput("방문 시각이 이미 지났습니다")
    if visit > datetime.now(SEOUL) + timedelta(days=365):
        raise InvalidInput("방문 시각은 1년 안으로 넣어 주세요")
    return visit
