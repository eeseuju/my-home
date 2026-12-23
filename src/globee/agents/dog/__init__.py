"""전세사기 탐지견. 매물을 판정하고, 승인되면 집보기 일정을 만든다."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from typing import TypedDict

import psycopg
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, model_validator

from globee.adapters.google_calendar import GoogleCalendar, open_calendar
from globee.agents.dog.rules import SEOUL, judge_ratio, listing_key, visit_time
from globee.core.contract import Action, ApprovalCard, PlatformContext, Step
from globee.core.db import connect
from globee.core.errors import InvalidInput, RejectedError

# shortcut: 어떤 글을 넣어도 이 가상 매물로 판정한다. U10(글 읽기), U11(실거래가)에서 바꾼다
SAMPLE = {
    "place": "OO동 OO빌라",
    "deposit": 29000,  # 만원
    "prices": [30500, 31000, 31000, 32000],  # 같은 지번의 매매 거래, 만원
}


class DogConfig(BaseModel):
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


class DogAgent:
    name = "dog"
    title = "전세사기탐지"
    schedule = "*/5 * * * *"
    run_on_accept = False  # 접수만 하고, 실행은 5분 스케줄이 한다
    config_model = DogConfig

    def __init__(
        self,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        db: Callable[[], AbstractContextManager[psycopg.Connection]] = connect,
    ) -> None:
        self.calendar = calendar
        self.db = db

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 5000:
            raise InvalidInput("매물 글은 1자 이상 5,000자 이하로 넣어 주세요")
        visit_at = _read_visit(payload.get("visit_at"))

        key = [ctx.installation_id, listing_key(text)]
        with self.db() as conn:
            conn.execute(
                "insert into dog_listings"
                " (installation_id, business_key, raw_text, visit_at)"
                " values (%s, %s, %s, %s)"
                " on conflict (installation_id, business_key) do nothing",
                [*key, text, visit_at],
            )
            row = conn.execute(
                "select id from dog_listings"
                " where installation_id = %s and business_key = %s",
                key,
            ).fetchone()
        return str(row["id"])

    def collect(self, ctx: PlatformContext) -> list[dict]:
        with self.db() as conn:
            rows = conn.execute(
                "select business_key, visit_at from dog_listings l"
                " where installation_id = %s and not exists ("
                "  select 1 from runs r where r.installation_id = l.installation_id"
                "  and r.business_key = l.business_key)"
                " order by created_at",
                [ctx.installation_id],
            ).fetchall()
        return [
            {
                "business_key": row["business_key"],
                "visit_at": row["visit_at"] and row["visit_at"].isoformat(),
            }
            for row in rows
        ]

    def business_key(self, item: dict) -> str:
        return item["business_key"]

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        config = ctx.config

        def judge(state: DogState) -> dict:
            grade, ratio = judge_ratio(
                SAMPLE["deposit"],
                SAMPLE["prices"],
                same_lot=True,
                danger=config.danger_ratio_pct,
                caution=config.caution_ratio_pct,
                minimum=config.min_comparables,
            )
            wanted = state["item"]["visit_at"]
            start = visit_time(
                datetime.now(SEOUL), datetime.fromisoformat(wanted) if wanted else None
            )
            return {
                "grade": grade,
                "ratio": ratio,
                "start": start.isoformat(),
                "end": (start + timedelta(minutes=config.visit_minutes)).isoformat(),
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

    def approval_card(self, state: dict) -> ApprovalCard:
        start = datetime.fromisoformat(state["start"])
        ratio = "계산할 수 없음" if state["ratio"] is None else f"{state['ratio']}%"
        return ApprovalCard(
            title=f"{state['grade']} · {SAMPLE['place']}"
            f" · 전세 {SAMPLE['deposit']:,}만 원",
            summary=[
                "연습용 가상 자료로 판정했어요. 넣은 글의 결과가 아니에요",
                f"전세가율 {ratio} (비교 거래 {len(SAMPLE['prices'])}건)",
                "참고용이며 법률 판단이 아니에요",
            ],
            planned=[f"캘린더 집보기 일정: {start:%Y-%m-%d %H:%M}"],
            approve_label="그래도 보러 간다",
            reject_label="여기서 멈춘다",
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        action = self.calendar().create_event_action()
        return {action.name: action}


def _read_visit(value: object) -> datetime | None:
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
