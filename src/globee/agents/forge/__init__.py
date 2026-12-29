"""멘탈리티제련소. 하소연을 정리하고 할 일 세금 고지서를 만든다."""

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, time, timedelta
from typing import Any, Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from globee.adapters.discord import Discord, open_discord
from globee.adapters.google_calendar import GoogleCalendar, open_calendar
from globee.adapters.llm import OpenAILLM, open_llm
from globee.adapters.todoist import Todoist, open_todoist
from globee.agents.forge import store
from globee.agents.forge.models import ForgeReport, ForgeSubmission, ForgeTodo
from globee.agents.forge.rules import (
    HELP_MESSAGE,
    find_slot,
    pick_steps,
    tax_blocks,
)
from globee.core.connections import NotLinked
from globee.core.contract import (
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Question,
    Record,
    Step,
)
from globee.core.db import transaction
from globee.core.errors import InvalidInput, RejectedError
from globee.core.models import Run
from globee.core.states import RunStatus

_HHMM = r"([01]\d|2[0-3]):[0-5]\d"
_OPEN = time(8, 0)
_CLOSE = time(23, 0)
_NOTICE_INPUT = "글은 LLM 회사(OpenAI)에 전달되고, 할 일 제목은 Todoist(연결이 없으면 앱)에 저장돼요."


class ForgeConfig(AgentConfig):
    max_blocks: int = Field(default=6, ge=1, le=6)
    window: str = "19:00-22:00"
    humor: Literal["gentle", "off"] = "gentle"
    report_days: int = Field(default=7, ge=1, le=30)
    todo_title_mode: Literal["action", "neutral"] = "action"

    @field_validator("affinity_first_loss", "affinity_second_loss")
    @classmethod
    def _never_drops(cls, value: int) -> int:
        return 0  # 안 쓴 날에 벌을 주지 않는다. 주인이나 관리자가 감점을 켜도 같다

    @field_validator("window")
    @classmethod
    def _check_window(cls, value: str) -> str:
        if not re.fullmatch(f"{_HHMM}-{_HHMM}", value):
            raise ValueError("window는 HH:MM-HH:MM 모양이어야 합니다")
        opens, closes = (time.fromisoformat(part) for part in value.split("-"))
        if opens < _OPEN or closes > _CLOSE:
            raise ValueError("window는 08:00~23:00 안이어야 합니다")
        start_min = opens.hour * 60 + opens.minute
        end_min = closes.hour * 60 + closes.minute
        if end_min - start_min < 60:
            raise ValueError("window는 60분 이상이어야 합니다")
        return value


def _due(start: datetime, number: int) -> datetime:
    """number번째(1부터) 10분 할 일의 마감. 찾은 빈 시간부터 이어 붙인다."""
    return start + timedelta(minutes=10 * number)


class ForgeState(TypedDict, total=False):
    # 원문, 문장 분류, KPT, 한마디는 넣지 않는다. 상태는 Checkpointer에 저장된다
    item: dict  # collect가 돌려준 대상 (business_key, attempt, submission_id)
    report_id: str
    skip_reason: str | None  # ""이면 조용히 끝내고, 글자가 있으면 알림에 쓴다
    blocks: int
    excuse_pct: int
    start: str
    titles: list[str]  # 승인에 꼭 필요한 할 일 제목만 예외로 둔다
    todo_title_mode: str
    humor: str


class ForgeAgent:
    name = "forge"
    title = "멘탈리티제련소"
    schedule: str | None = "0 * * * *"  # 원문 24시간 약속: 매시간 + 23시간 기준 삭제
    run_on_startup = True  # 앱이 꺼져 있던 동안 밀린 삭제를 켜자마자 돌린다
    run_on_accept = True
    # 대상에는 접수 번호뿐이다. 지운 글은 다시 읽지 못해 되살아나지 않는다
    retry_saved_item = True
    has_overview = False  # 현황 글이 없어 `/현황`에 넣지 않는다
    write_payload: dict = {}  # 일기. 입력 창으로만 받는다(채팅에 말로는 받지 않는다)
    write_command = {
        "name": "일기",
        "description": "오늘 있었던 일을 입력 창으로 적어요",
        "fields": {},
    }
    config_model: type[BaseModel] = ForgeConfig
    notices: dict[RunStatus, str] = {
        RunStatus.WAITING_APPROVAL: "확인할 고지서가 있어요. 웹에서 봐 주세요.",
        RunStatus.SUCCEEDED: "할 일 세금 고지서를 처리했어요.",
        RunStatus.COMPENSATED: "만들다 실패해서 되돌렸어요.",
        RunStatus.MANUAL_REQUIRED: "직접 확인할 항목이 있어요. 웹에서 봐 주세요.",
        RunStatus.SKIPPED: "",
        RunStatus.REJECTED: "",
        RunStatus.EXPIRED: "",
    }

    def __init__(
        self,
        todoist: Callable[[], Todoist] = open_todoist,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        discord: Callable[[], Discord] = lambda: open_discord("forge"),
        llm: Callable[[], OpenAILLM] = open_llm,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
    ) -> None:
        self.todoist = todoist
        self.calendar = calendar
        self.discord = discord
        self.llm = llm
        self.db = db

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        if "question" in payload:
            return store.answer(ctx, payload, db=self.db)
        if "report" in payload or "action" in payload:
            return store.manage(ctx, payload, self.db, days=ctx.config.report_days)
        accepted_id = store.accept(ctx, payload, db=self.db)
        ctx.earn("write", f"write:{accepted_id}")  # 같은 접수는 한 번
        return accepted_id

    def questions(self, ctx: PlatformContext) -> list[Question]:
        return store.questions(ctx, db=self.db)

    def overview(self, ctx: PlatformContext) -> list[str]:
        """core는 questions와 overview가 둘 다 있어야 질문을 읽는다(Asks)."""
        return []

    def cleanup(self, ctx: PlatformContext) -> None:
        """기한 지난 원문과 정리를 지운다. 꺼 두어도 24시간 약속은 지킨다."""
        store.purge(ctx.installation_id, db=self.db)

    def todos(self, ctx: PlatformContext) -> list[dict]:
        """앱에 저장한 할 일."""
        return store.list_todos(ctx.installation_id, db=self.db)

    def check_todo(self, ctx: PlatformContext, todo_id: UUID, done: bool) -> bool:
        return store.check_todo(ctx.installation_id, todo_id, done, db=self.db)

    def erase(self, ctx: PlatformContext) -> None:
        """이 설치의 접수와 정리(일기 포함)를 모두 지운다."""
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            session.execute(delete(ForgeTodo).where(ForgeTodo.installation_id == mine))
            session.execute(
                delete(ForgeReport).where(ForgeReport.installation_id == mine)
            )
            session.execute(
                delete(ForgeSubmission).where(ForgeSubmission.installation_id == mine)
            )

    def collect(self, ctx: PlatformContext) -> list[dict]:
        self.cleanup(ctx)
        return store.pending(ctx.installation_id, db=self.db)

    def business_key(self, item: dict) -> str:
        return item["business_key"]

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        config: ForgeConfig = ctx.config

        def extract(state: ForgeState) -> dict:
            submission_id = state["item"]["submission_id"]
            report_id = store.extract(
                ctx.installation_id,
                submission_id,
                llm=self.llm,
                db=self.db,
                targets=ctx.handoff_targets,
                days=config.report_days,
            )
            report, body = store.load_report(ctx.installation_id, report_id, db=self.db)
            if report.safety_stop or body is None:
                return {"report_id": report_id, "skip_reason": ""}
            if report.move_state in ("asked", "moving", "moved"):
                return {"report_id": report_id, "skip_reason": ""}
            if not body["candidates"]:
                return {"report_id": report_id, "skip_reason": ""}
            return {"report_id": report_id, "skip_reason": None}

        def plan(state: ForgeState) -> dict:
            report, body = store.load_report(
                ctx.installation_id, state["report_id"], db=self.db
            )
            if report.safety_stop or body is None:
                return {"skip_reason": ""}
            blocks = tax_blocks(
                report.excuse_chars,
                report.counted_chars,
                max_blocks=config.max_blocks,
            )
            steps = pick_steps(body["candidates"], blocks)
            if not steps:
                return {"skip_reason": ""}
            actual = len(steps)
            now = datetime.now(store.SEOUL)
            busy = self.calendar().busy(now, now + timedelta(days=2))
            slot = find_slot(busy, now, config.window, actual * 10)
            if slot is None:
                return {"skip_reason": "빈 시간이 없어요"}
            titles = (
                [f"제련 {i}/{actual}" for i in range(1, actual + 1)]
                if config.todo_title_mode == "neutral"
                else steps
            )
            store.save_bill(
                ctx.installation_id, state["report_id"], titles, actual, db=self.db
            )
            excuse_pct = (
                round(100 * report.excuse_chars / report.counted_chars)
                if report.counted_chars
                else 0
            )
            return {
                "skip_reason": None,
                "blocks": actual,
                "excuse_pct": excuse_pct,
                "start": slot.isoformat(),
                "titles": titles,
                "todo_title_mode": config.todo_title_mode,
                "humor": config.humor,
            }

        def approval(state: ForgeState) -> dict:
            ctx.request_approval(self.approval_card(state))
            return {}

        def apply(state: ForgeState) -> dict:
            start = datetime.fromisoformat(state["start"])
            if start <= datetime.now(store.SEOUL):
                raise RejectedError("시간이 지났어요. 다시 실행해 주세요")
            steps: list[Step] = [
                Step(
                    "todo.create_task",
                    {"title": title, "due": _due(start, i).isoformat()},
                    item=str(i),
                )
                for i, title in enumerate(state["titles"], 1)
            ]
            content = (
                f"🧾 할 일 세금 고지서 · 10분 × {state['blocks']}칸"
                f" · 시작 {start:%Y-%m-%d %H:%M}"
            )
            if state["humor"] != "off":  # 한마디만 붙인다. KPT와 핑계 비중은 안 보낸다
                try:
                    _, body = store.load_report(
                        ctx.installation_id, state["report_id"], db=self.db
                    )
                except RejectedError:  # 그 사이 정리가 지워졌으면 한마디만 뺀다
                    body = None
                if quip := (body or {}).get("quip"):
                    content += f"\n{quip}"
            steps.append(Step("discord.post_message", {"content": content}))
            ctx.execute(steps)
            return {}

        graph = StateGraph(ForgeState)
        graph.add_node("extract", extract)
        graph.add_node("plan", plan)
        graph.add_node("approval", approval)
        graph.add_node("apply", apply)
        graph.add_edge(START, "extract")
        graph.add_conditional_edges(
            "extract",
            lambda state: "plan" if state["skip_reason"] is None else END,
            ["plan", END],
        )
        graph.add_conditional_edges(
            "plan",
            lambda state: "approval" if state["skip_reason"] is None else END,
            ["approval", END],
        )
        graph.add_edge("approval", "apply")
        graph.add_edge("apply", END)
        return graph

    def approval_card(self, state: ForgeState) -> ApprovalCard:
        start = datetime.fromisoformat(state["start"])
        planned = [
            *(
                f"할 일: {title} ({_due(start, i):%H:%M})"
                for i, title in enumerate(state["titles"], 1)
            ),
            "디스코드: 고지서 (칸 수, 시각, 한마디)",
        ]
        return ApprovalCard(
            title=f"🧾 할 일 세금 고지서 · 10분 × {state['blocks']}칸",
            summary=[
                f"핑계 비중 {state['excuse_pct']}%",
                f"시작 {start:%Y-%m-%d %H:%M}",
            ],
            planned=planned,
            approve_label="고지서 받기",
            reject_label="거절",
        )

    def chat_card(self, card: dict) -> dict:
        """채팅방에 올릴 승인 카드. 핑계 비중과 할 일 제목을 뺀다."""
        rest = [line for line in card["planned"] if not line.startswith("할 일: ")]
        count = len(card["planned"]) - len(rest)
        return card | {
            "summary": [s for s in card["summary"] if s.startswith("시작 ")],
            "planned": [f"할 일 {count}개 (제목은 웹에서 확인)", *rest],
        }

    def records(self, ctx: PlatformContext) -> list[Record]:
        """지난 정리 결과(최대 50건). 원문, 문장, KPT, 한마디는 넣지 않는다."""
        key_id = store.Keys().key_id
        with self.db() as session:
            reports = session.scalars(
                select(ForgeReport)
                .where(
                    ForgeReport.installation_id == UUID(ctx.installation_id),
                    ForgeReport.key_id == key_id,
                )
                .order_by(ForgeReport.created_at.desc())
                .limit(50)
            ).all()
            return [_record(report) for report in reports]

    def view(self, ctx: PlatformContext, query: dict[str, str]) -> dict[str, Any]:
        """정리 결과 상세 또는 목록. 읽기만 하고 실행을 만들지 않는다."""
        if "report_id" in query:
            try:
                report_id = str(UUID(query["report_id"]))
            except ValueError:
                raise InvalidInput("올바른 정리 번호가 아니에요") from None
            try:
                report, body = store.load_report(
                    ctx.installation_id, report_id, db=self.db
                )
            except RejectedError:
                raise InvalidInput("정리 결과를 찾을 수 없어요") from None
            if report.safety_stop:
                return {
                    "id": str(report.id),
                    "safety_stop": True,
                    "message": HELP_MESSAGE,
                    "kept": False,
                    "move_state": None,
                    "created_at": report.created_at.isoformat(),
                }
            if report.move_state == "moved":
                return {
                    "id": str(report.id),
                    "safety_stop": False,
                    "move_state": "moved",
                    "move_at": report.move_at.isoformat() if report.move_at else None,
                    "created_at": report.created_at.isoformat(),
                }
            config: ForgeConfig = ctx.config
            blocks = tax_blocks(
                report.excuse_chars,
                report.counted_chars,
                max_blocks=config.max_blocks,
            )
            detail = dict(body) if body else {}
            if config.humor == "off":
                detail["quip"] = ""
            return {
                "id": str(report.id),
                "safety_stop": False,
                "kept": report.kept,
                "move_state": report.move_state,
                "excuse_chars": report.excuse_chars,
                "counted_chars": report.counted_chars,
                "blocks": blocks,
                "created_at": report.created_at.isoformat(),
                "delete_after": (
                    report.delete_after.isoformat() if report.delete_after else None
                ),
                "run_status": store.run_status(
                    ctx.installation_id, report.submission_id, db=self.db
                ),
                **detail,
            }

        kept_only: bool | None = None
        if "kept" in query:
            if query["kept"] not in ("true", "false"):
                raise InvalidInput("kept 값은 true 또는 false여야 합니다")
            kept_only = query["kept"] == "true"
        key_id = store.Keys().key_id
        status = (  # 정리마다 가장 최근 실행의 상태. 목록과 한 번에 읽는다
            select(Run.status)
            .join(
                ForgeSubmission,
                and_(
                    Run.installation_id == ForgeSubmission.installation_id,
                    Run.business_key == ForgeSubmission.input_key,
                ),
            )
            .where(ForgeSubmission.id == ForgeReport.submission_id)
            .order_by(Run.attempt.desc())
            .limit(1)
            .correlate(ForgeReport)
            .scalar_subquery()
        )
        stmt = select(ForgeReport, status).where(
            ForgeReport.installation_id == UUID(ctx.installation_id),
            ForgeReport.key_id == key_id,
        )
        if kept_only is not None:
            stmt = stmt.where(ForgeReport.kept.is_(kept_only))
        with self.db() as session:
            rows = session.execute(
                stmt.order_by(ForgeReport.created_at.desc()).limit(50)
            ).all()
            return {
                "reports": [_summary(*row) for row in rows],
                "notice": _NOTICE_INPUT,
            }

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        try:
            todo = self.todoist().create_task_action()
        except NotLinked:  # 남의 글로브에 Todoist가 없으면 앱에 저장한다
            todo = store.local_todo_action(ctx.installation_id, db=self.db)
        found = [
            todo,
            self.discord().post_message_action(),
        ]
        return {action.name: action for action in found}


def _excuse_pct(report: ForgeReport) -> int:
    return (
        round(100 * report.excuse_chars / report.counted_chars)
        if report.counted_chars
        else 0
    )


def _record(report: ForgeReport) -> Record:
    if report.safety_stop:
        return Record(
            id=str(report.id),
            title="할 일 만들기를 멈췄어요",
            summary="도움 안내를 보여 드렸어요",
            status="안전 중단",
            at=report.created_at,
        )
    if report.move_state == "moved":
        return Record(
            id=str(report.id),
            title="다른 방으로 넘긴 글",
            summary="원래 방에서는 글을 지웠어요",
            status="넘김",
            at=report.move_at or report.created_at,
        )
    pct = _excuse_pct(report)
    if report.move_state in ("asked", "moving"):
        status = "넘길지 묻는 중"
    elif report.kept:
        status = "일기"
    else:
        status = "정리 완료"
    return Record(
        id=str(report.id),
        title=f"제련 기록 · 핑계 비중 {pct}%",
        summary=f"핑계 글자 {report.excuse_chars}자 / 기준 {report.counted_chars}자",
        status=status,
        at=report.created_at,
    )


def _summary(report: ForgeReport, run_status: str | None) -> dict[str, Any]:
    return {
        "id": str(report.id),
        "safety_stop": report.safety_stop,
        "kept": report.kept,
        "move_state": report.move_state,
        "run_status": run_status,
        "excuse_pct": 0 if report.safety_stop else _excuse_pct(report),
        "created_at": report.created_at.isoformat(),
        "delete_after": (
            report.delete_after.isoformat() if report.delete_after else None
        ),
    }
