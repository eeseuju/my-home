"""캘린더 요정. 일정 요청을 받아 겹침을 확인하고, 승인되면 캘린더와 Discord에 쓴다.

캘린더에 실제로 쓰는 요정은 정린 담당 중 이 요정뿐이다. 다른 요정은 ctx.send로 맡긴다.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.discord import Discord, open_discord
from globee.adapters.google_calendar import GoogleCalendar, open_calendar
from globee.adapters.llm import OpenAILLM, open_llm
from globee.agents.calendar.models import CalendarRequest
from globee.agents.calendar.schema import (
    PART_TIMES,
    READ_EVENT,
    SEOUL,
    RequestIn,
    TextEvent,
    check_event,
)
from globee.core import store
from globee.core.contract import (
    MAX_ATTEMPTS,
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Question,
    Step,
)
from globee.core.db import transaction
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError
from globee.core.models import LocalEvent
from globee.core.states import RunStatus

FROM = {"user": "직접 요청", "organizer": "정리 요정", "fridge": "냉장고 요정"}
VERB = {"create": "새 일정 만들기", "update": "일정 고치기", "cancel": "취소 표시하기"}
DAYS = "월화수목금토일"


class NotAnEvent(RejectedError):
    """글을 일정으로 읽지 못했다."""


class PastEvent(RejectedError):
    """이미 지난 시간이다."""


class CalendarConfig(AgentConfig):
    default_start: str = Field(default="10:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    look_back_days: int = Field(default=30, ge=1, le=90)  # 이보다 오래된 요청은 안 본다


class CalendarState(TypedDict, total=False):
    item: dict  # {"request_id", "attempt"}. 원문은 넣지 않는다
    kind: str  # create, update, cancel
    source: str
    event_id: str | None
    old_title: str
    title: str
    start: str
    end: str
    all_day: bool
    moved: bool  # 시간이 바뀌는지
    guessed_time: bool  # 시각이 글에 없어 기본값을 썼는지
    overlap: bool | None  # 다른 일정과 겹치는지. 확인하지 못했으면 None
    note: str


class CalendarAgent:
    name = "calendar"
    title = "캘린더 요정"
    schedule: str | None = "*/5 * * * *"  # 다른 요정이 맡긴 요청을 놓치지 않게
    run_on_accept = True
    failed_says = {  # 접수했지만 카드를 올리지 못한 이유
        "NotAnEvent": "날짜를 찾지 못해 일정을 넣지 않았어요."
        " 날짜와 함께 적어 주세요. 예: 12월 31일 저녁 7시 민지 만나기",
        "PastEvent": "이미 지난 시간이라 일정을 넣지 않았어요",
    }
    nothing_new = (
        "오늘 이미 보낸 글이라 다시 하지 않았어요. 위에 올라온 카드를 확인하거나"
        " 글을 조금 바꿔서 보내 주세요"
    )
    write_payload = {"kind": "text"}
    chat_jobs = {"날짜가 있는 약속을 일정에 넣기": {"kind": "text", "text": None}}
    runs_after_answer = True  # 다른 요정이 맡긴 일을 곧바로 한다
    config_model: type[BaseModel] = CalendarConfig

    def __init__(
        self,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        discord: Callable[[str], Discord] = open_discord,
        llm: Callable[[], OpenAILLM] = open_llm,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
    ) -> None:
        self.calendar, self.discord, self.llm, self.db = calendar, discord, llm, db

    # ---------- 접수 ----------

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        try:
            request = RequestIn(**payload)
        except (ValidationError, TypeError):
            raise InvalidInput("일정 요청의 형식이 올바르지 않습니다") from None
        key = {
            "installation_id": UUID(ctx.installation_id),
            "request_key": request.key(f"{datetime.now(SEOUL):%Y-%m-%d}"),
        }
        with self.db() as session:
            session.execute(
                insert(CalendarRequest)
                .values(
                    **key,
                    source=request.source,
                    kind=request.kind,
                    event_id=request.event_id,
                    title=request.title,
                    starts_at=request.start,
                    ends_at=request.end,
                    raw_text=request.text,
                    note=request.note,
                )
                .on_conflict_do_nothing(index_elements=list(key))
            )
            found = session.scalar(select(CalendarRequest.id).filter_by(**key))
        return str(found)

    def erase(self, ctx: PlatformContext) -> None:
        """이 설치의 일정 요청과 앱에 저장한 일정을 지운다. 구글 캘린더의 일정은 남는다."""
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            session.execute(
                delete(CalendarRequest).where(CalendarRequest.installation_id == mine)
            )
            # 앱 달력은 글로브에 하나라 다른 요정이 넣은 일정도 같이 지운다
            session.execute(
                delete(LocalEvent).where(
                    LocalEvent.workspace_id == UUID(ctx.workspace_id)
                )
            )

    def collect(self, ctx: PlatformContext) -> list[dict]:
        mine = UUID(ctx.installation_id)
        since = datetime.now(SEOUL) - timedelta(days=ctx.config.look_back_days)
        with self.db() as session:
            ids = session.scalars(
                select(CalendarRequest.id)
                .where(
                    CalendarRequest.installation_id == mine,
                    CalendarRequest.created_at > since,
                )
                .order_by(CalendarRequest.created_at)
            ).all()
            runs = store.latest_runs(session, mine, [f"request:{i}" for i in ids])
        items = []
        for request_id in ids:
            last = runs.get(f"request:{request_id}")
            if last is None:
                attempt = 1
            elif (
                # 승인한 사이에 다른 일정이 생겨 못 넣었으면, 겹침을 보여 주고 다시 묻는다
                last.status == RunStatus.FAILED
                and "EventOverlap" in last.errors
                and last.attempt < MAX_ATTEMPTS
            ):
                attempt = last.attempt + 1
            else:
                continue
            items.append({"request_id": str(request_id), "attempt": attempt})
        return items

    def business_key(self, item: dict) -> str:
        return f"request:{item['request_id']}"

    # ---------- 그래프 ----------

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        def load(state: CalendarState) -> dict:
            with self.db() as session:
                row = session.get(CalendarRequest, UUID(state["item"]["request_id"]))
                if row is None or str(row.installation_id) != ctx.installation_id:
                    raise RejectedError("없는 요청입니다")
                found: dict[str, Any] = {
                    "kind": row.kind,
                    "source": row.source,
                    "event_id": row.event_id,
                    "title": row.title or "",
                    "note": row.note,
                    "guessed_time": False,
                }
                if row.starts_at and row.ends_at:
                    found["start"] = row.starts_at.astimezone(SEOUL).isoformat()
                    found["end"] = row.ends_at.astimezone(SEOUL).isoformat()
            return found

        def read_text(state: CalendarState) -> dict:
            """글로 적은 요청을 LLM이 일정으로 바꾼다."""
            with self.db() as session:
                row = session.get(CalendarRequest, UUID(state["item"]["request_id"]))
                raw = (row and row.raw_text) or ""
            now = datetime.now(SEOUL)
            event = self.llm().extract(
                f"{READ_EVENT}\n- 오늘은 {now:%Y-%m-%d}({DAYS[now.weekday()]})이다.",
                raw,
                TextEvent,
                check=check_event,
            )
            if not event.is_event:
                raise NotAnEvent("일정으로 읽을 수 없는 글입니다")
            clock = event.start_time or PART_TIMES.get(
                event.part_of_day or "", ctx.config.default_start
            )
            start = datetime.fromisoformat(f"{event.date} {clock}")
            start = start.replace(tzinfo=SEOUL)
            return {
                "kind": "create",
                "title": event.title.strip(),
                "start": start.isoformat(),
                "end": (start + timedelta(minutes=event.minutes)).isoformat(),
                "guessed_time": event.start_time is None,
            }

        def check(state: CalendarState) -> dict:
            """고칠 일정이 있는지, 지난 시간은 아닌지, 겹치지 않는지 본다. 읽기만 한다."""
            calendar = self.calendar()
            found: dict[str, Any] = {"all_day": False, "moved": True, "old_title": ""}
            if state["kind"] != "create":
                old = calendar.event(state["event_id"] or "")
                if old is None:
                    raise RejectedError("고칠 일정이 없습니다")
                found["old_title"] = old.title
                found["all_day"] = old.all_day
                if state["kind"] == "cancel":
                    found["title"] = f"[취소] {old.title}"
                start = _when(state.get("start")) or old.start
                end = _when(state.get("end")) or old.end
                found["moved"] = (start, end) != (old.start, old.end)
                if found["all_day"] and found["moved"]:
                    raise RejectedError("종일 일정은 제목만 고칩니다")
            else:
                start = datetime.fromisoformat(state["start"])
                end = datetime.fromisoformat(state["end"])
            if end <= datetime.now(SEOUL) or (
                found["moved"] and start <= datetime.now(SEOUL)
            ):
                raise PastEvent("이미 지난 시간입니다")

            overlap: bool | None = False
            if found["moved"]:
                try:
                    if state["kind"] == "create":
                        overlap = bool(calendar.busy(start, end))
                    else:
                        overlap = any(
                            other.id != state["event_id"] and other.busy
                            for other in calendar.events(start, end)
                        )
                except LookupUnavailable:  # 쓰기 직전에 어댑터가 다시 확인한다
                    overlap = None
            return {
                **found,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "overlap": overlap,
            }

        def approval(state: CalendarState) -> dict:
            # 재개하면 이 노드는 처음부터 다시 돈다. 여기서 외부에 쓰지 않는다
            ctx.request_approval(self.approval_card(state))
            return {}

        def apply(state: CalendarState) -> dict:
            event = {
                "title": state["title"],
                "start": state["start"],
                "end": state["end"],
                # 겹친다는 경고를 보고 승인했을 때만 겹쳐서 넣는다
                "allow_overlap": bool(state.get("overlap")),
            }
            if state["kind"] == "create":
                write = Step(
                    "calendar.create_event", {**event, "description": state["note"]}
                )
            else:
                write = Step(
                    "calendar.update_event", {**event, "event_id": state["event_id"]}
                )
            # 카드가 거절되면 앞에서 바꾼 캘린더를 core가 되돌린다
            card = Step("discord.post_message", {"content": _message(state)})
            ctx.execute([write, card])
            return {}

        graph = StateGraph(CalendarState)
        graph.add_node("load", load)
        graph.add_node("read_text", read_text)
        graph.add_node("check", check)
        graph.add_node("approval", approval)
        graph.add_node("apply", apply)
        graph.add_edge(START, "load")
        graph.add_conditional_edges(
            "load",
            lambda state: "read_text" if state["kind"] == "text" else "check",
            ["read_text", "check"],
        )
        graph.add_edge("read_text", "check")
        graph.add_edge("check", "approval")
        graph.add_edge("approval", "apply")
        graph.add_edge("apply", END)
        return graph

    def approval_card(self, state: CalendarState) -> ApprovalCard:
        summary = [f"맡긴 곳: {FROM[state['source']]}", f"시간: {_span(state)}"]
        if state["old_title"]:
            summary.append(f"지금 제목: {state['old_title']}")
        if state["guessed_time"]:
            summary.append("⚠️ 시각이 없어서 기본 시각으로 잡았어요")
        if state.get("overlap"):
            summary.append("⚠️ 이 시간에 다른 일정이 있어요. 승인하면 겹쳐서 넣어요")
        elif state.get("overlap") is None:
            summary.append("이 시간에 다른 일정이 있는지 확인하지 못했어요")
        return ApprovalCard(
            title=f"📅 {VERB[state['kind']]}",
            summary=summary,
            planned=[
                f"Google Calendar: {state['title']}",
                "Discord: 계획 카드 1개 올리기",
            ],
            approve_label="겹쳐도 넣기" if state.get("overlap") else "캘린더에 넣기",
            reject_label="넣지 않기",
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        calendar = self.calendar()
        actions = [
            calendar.create_event_action(),
            calendar.update_event_action(),
            self.discord(self.name).post_message_action(),
        ]
        return {action.name: action for action in actions}

    # ---------- 질문과 현황 ----------

    def questions(self, ctx: PlatformContext) -> list[Question]:
        return []  # 물을 것이 있으면 맡긴 요정이 묻는다

    def overview(self, ctx: PlatformContext) -> list[str]:
        now = datetime.now(SEOUL)
        events = self.calendar().events(now, now + timedelta(days=14))
        return [
            f"{e.start:%m/%d}({DAYS[e.start.weekday()]}) "
            + ("종일" if e.all_day else f"{e.start.astimezone(SEOUL):%H:%M}")
            + f" · {e.title or '제목 없음'}"
            for e in events[:20]
        ] or ["앞으로 2주 동안 일정이 없어요"]

    def view(self, ctx: PlatformContext, query: dict[str, str]) -> dict:
        """화면의 일정 목록. 이번 주 월요일부터 2주 뒤까지, 제목과 시각만 준다."""
        now = datetime.now(SEOUL)
        monday = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=now.weekday()
        )
        events = self.calendar().events(monday, now + timedelta(days=14))
        return {
            "events": [
                {
                    "title": e.title or "제목 없음",
                    # 화면은 시간대를 떼고 읽으므로 서울 시각으로 준다
                    "start": e.start.astimezone(SEOUL).isoformat(),
                    "end": e.end.astimezone(SEOUL).isoformat(),
                    "all_day": e.all_day,
                }
                for e in events
            ]
        }


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _span(state: CalendarState) -> str:
    start = datetime.fromisoformat(state["start"]).astimezone(SEOUL)
    end = datetime.fromisoformat(state["end"]).astimezone(SEOUL)
    day = f"{start:%Y-%m-%d}({DAYS[start.weekday()]})"
    return f"{day} 종일" if state["all_day"] else f"{day} {start:%H:%M}~{end:%H:%M}"


def _message(state: CalendarState) -> str:
    lines = [f"📅 **{state['title']}**", _span(state)]
    if state["note"]:
        lines.append(state["note"])
    return "\n".join(lines)[:1900]
