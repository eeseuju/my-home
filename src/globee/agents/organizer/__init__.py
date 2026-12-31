"""정리 요정. 앞으로 10일을 미리 보고 약속, 선물, 빈 주말을 챙긴다.

캘린더에 직접 쓰지 않는다. 정해진 계획은 캘린더 요정에게 맡기고, 승인도 거기서 받는다.
실행은 두 종류다.
- scan: 일정 종류를 나누고 첫 질문을 한다
- pick: 후보를 추천하고 하나를 고르게 한다. 다시 추천하면 다음 회차로 새로 실행한다
그 사이의 질문(동네, 예산, 시간, 선물 준비)은 organizer_plans.status가 단계를 기억한다.

선물은 '준비 완료'나 '준비 안 하기'를 고를 때까지 끝나지 않는다. '다음에 알림 받기'를
누르거나 답하지 않으면 멈춘 단계부터 일정 전날까지 다시 묻는다.
"""

import logging
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, time, timedelta
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from globee.adapters.google_calendar import Event, GoogleCalendar, open_calendar
from globee.adapters.google_sheets import GoogleSheet, open_sheet
from globee.adapters.llm import OpenAILLM, open_llm
from globee.agents.organizer import places, rules, store
from globee.agents.organizer.models import (
    OrganizerCandidate,
    OrganizerInterest,
    OrganizerPlan,
)
from globee.agents.organizer.rules import SEOUL
from globee.agents.organizer.schema import (
    PICK,
    SEARCH,
    SORT_EVENT,
    EventKind,
    Picks,
    Search,
)
from globee.core import store as core_store
from globee.core.contract import (
    MAX_ATTEMPTS,
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Question,
)
from globee.core.db import transaction
from globee.core.errors import (
    InvalidInput,
    LookupUnavailable,
    RejectedError,
    RetryableError,
)
from globee.core.models import Run
from globee.core.states import RunStatus

log = logging.getLogger(__name__)
REROLL = "다시 추천"
DAYS = "월화수목금토일"
FOOD_DB = "서울 음식관광 DB"
MAX_LISTED = 40  # LLM에 한 번에 보여 줄 관심 목록
MAX_SEARCH_ROUND = 5  # 같은 조건으로는 다시 추천을 눌러도 웹 검색을 이만큼만 한다
READY = "준비할래요"
OTHER_GIFT = "다른 선물 추천받기"
NEW_TERMS = "종류와 예산 다시 적기"
LATER = "다음에 알림 받기"
NO_GIFT = "선물 준비 안 하기"
WANT = {"meal": "식사 장소", "gift": "선물", "out": "외출", "home": "실내 활동"}
SEARCH_WANT = {
    "meal": "식사 장소 (음식점)",
    "gift": "선물 (온라인에서 살 수 있는 상품)",
    "out": "주말 외출 (전시, 행사, 산책, 맛집)",
    "home": "집에서 할 만들기나 실내 활동",
}
FIRST = {  # 첫 질문의 버튼 -> 저장할 답
    "friend": {"식사": "meal", "다른 계획": "other"},
    "weekend": {"외출": "out", "집에서": "home"},
}
STOP = {"stop": "이번엔 그만할래요"}


class OrganizerConfig(AgentConfig):
    lead_days: int = Field(default=10, ge=1, le=60)  # 며칠 뒤까지 볼지
    interest_tab: str = Field(default="", max_length=100)  # 비우면 .env의 탭 이름


class OrganizerState(TypedDict, total=False):
    item: dict
    kind: str  # friend, gift, weekend. 챙길 것이 없으면 빈 글자
    event_title: str
    answer: str
    candidates: list[dict]
    choice: str
    last_search: bool  # 이 조건으로는 웹 검색을 더 하지 않는다


class OrganizerAgent:
    name = "organizer"
    title = "정리 요정"
    schedule: str | None = "0 9 * * *"
    run_on_accept = True
    nothing_new = (
        "새로 물어볼 일정이 없어요. 이미 물어본 일정과 약속이나 기념일이 아닌 일정은"
        " 다시 묻지 않아요. 답하지 않은 카드가 있으면 위로 올려 확인해 주세요"
    )
    config_model: type[BaseModel] = OrganizerConfig

    def __init__(
        self,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        sheet: Callable[[], GoogleSheet] = open_sheet,
        llm: Callable[[], OpenAILLM] = open_llm,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        interest_tab: Callable[[], str] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(SEOUL),
    ) -> None:
        self.calendar, self.sheet, self.llm, self.db = calendar, sheet, llm, db
        self.interest_tab, self.now = interest_tab or _env_tab, now

    # ---------- 답 받기 ----------

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        """{"scan": true}면 지금 확인한다. 나머지는 질문의 답이다."""
        if payload == {"scan": True}:
            return "scan"
        mine = UUID(ctx.installation_id)
        plan_id, step = _read_question(payload.get("question"))
        answer, fields = payload.get("answer"), payload.get("fields") or {}
        if not isinstance(fields, dict) or not all(
            isinstance(v, str) and len(v) <= 200 for v in fields.values()
        ):
            raise InvalidInput("답의 형식이 올바르지 않습니다")
        with self.db() as session:
            plan = store.get_plan(session, mine, plan_id)
            chosen = store.selected(session, plan_id) if plan else None
        if plan is None or plan.status != step:
            raise InvalidInput("이미 지나간 질문이에요")

        if answer == "stop":
            self._move(plan, "stopped")
        elif answer == "later" and plan.kind == "gift":
            self._snooze(plan)
        elif answer == "other" and step == "preparing":
            self._move(plan, _reroll_to(plan), round=plan.round + 1)
        elif step == "asking" and plan.answer == "other":
            note = fields.get("note", "").strip()
            if not note:
                raise InvalidInput("계획을 적어 주세요")
            self._hand_over(ctx, plan, f"{plan.event_title} · {note}", "")
        elif step == "asking":
            budget = rules.parse_won(fields.get("budget", ""))
            about = fields.get("area" if plan.answer == "meal" else "category", "")
            if budget is None or not about.strip():
                raise InvalidInput("빈칸 없이, 예산은 30000이나 3만처럼 적어 주세요")
            where = "area" if plan.answer == "meal" else "category"
            self._move(
                plan,
                "recommending",
                budget_won=budget,
                terms_round=plan.round,
                **{where: about.strip()},
            )
        elif step == "timing" and chosen is not None:
            try:
                start, end = rules.read_time(
                    fields.get("day", ""),
                    fields.get("start", ""),
                    fields.get("hours", ""),
                    plan.target_date,
                )
            except ValueError:
                raise InvalidInput(
                    "요일은 토나 일, 시작은 14:00, 시간은 2처럼 적어 주세요"
                ) from None
            self._hand_over(
                ctx, plan, f"[모임] {chosen.title}", _note(chosen), start, end
            )
        elif step == "preparing" and answer == "ready" and chosen is not None:
            title = f"{plan.event_title} (🎁 선물 준비 완료)"
            self._hand_over(ctx, plan, title, f"선물: {chosen.title}")
        else:
            raise InvalidInput("고를 수 없는 답이에요")
        return str(plan_id)

    def _move(self, plan: OrganizerPlan, new: str, **values: Any) -> None:
        if plan.kind == "gift":  # 답이 없으면 내일 다시 묻는다
            tomorrow = self.now().date() + timedelta(days=1)
            values = {"remind_on": tomorrow, "snoozed": False} | values
        with self.db() as session:
            if not store.move_plan(session, plan.id, plan.status, new, **values):
                raise InvalidInput("이미 지나간 질문이에요")

    def _snooze(self, plan: OrganizerPlan) -> None:
        """단계는 그대로 두고 다시 알릴 날만 적는다."""
        remind = rules.remind_day(self.now(), plan.target_date)
        self._move(plan, plan.status, remind_on=remind, snoozed=True)

    def _can_wait(self, target: date) -> bool:
        """다시 알릴 날이 남았는지. 당일에는 알리지 않는다."""
        return self.now().date() + timedelta(days=1) < target

    def _hand_over(
        self,
        ctx: PlatformContext,
        plan: OrganizerPlan,
        title: str,
        note: str,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> None:
        """캘린더 요정에게 맡긴다. 요청 키가 같아서 두 번 불러도 요청은 하나다."""
        request: dict[str, Any] = {
            "kind": "update" if plan.calendar_event_id else "create",
            "source": self.name,
            "request_key": str(plan.id),
            "title": title[:200],
            "note": note[:1200],
        }
        if plan.calendar_event_id:
            request["event_id"] = plan.calendar_event_id
        if start and end:
            request |= {"start": start.isoformat(), "end": end.isoformat()}
        ctx.send("calendar", request)
        self._move(plan, "handed")

    # ---------- 할 일 모으기 ----------

    def erase(self, ctx: PlatformContext) -> None:
        """이 설치의 모임과 관심사를 지운다. 장소 자료는 함께 쓰는 것이라 남는다."""
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            plans = select(OrganizerPlan.id).where(
                OrganizerPlan.installation_id == mine
            )
            session.execute(
                delete(OrganizerCandidate).where(OrganizerCandidate.plan_id.in_(plans))
            )
            session.execute(
                delete(OrganizerPlan).where(OrganizerPlan.installation_id == mine)
            )
            session.execute(
                delete(OrganizerInterest).where(
                    OrganizerInterest.installation_id == mine
                )
            )

    def collect(self, ctx: PlatformContext) -> list[dict]:
        mine, today = UUID(ctx.installation_id), self.now().date()
        with self.db() as session:
            waiting = store.list_plans(session, mine, today, "deciding", "recommending")
            planned = [(plan, _plan_item(plan)) for plan in waiting]
            runs = core_store.latest_runs(
                session, mine, [self.business_key(item) for _, item in planned]
            )
            items: list[dict] = []
            gifts: list[dict] = []
            for plan, item in planned:
                run = runs.get(self.business_key(item))
                if run is not None and run.status == RunStatus.REJECTED:
                    # 준비하지 않거나 추천에서 그만두면 계획도 끝낸다
                    store.move_plan(session, plan.id, plan.status, "stopped")
                elif plan.kind != "gift" or run is None:
                    items.append(item)
                elif _ask_again(plan, run, today):
                    gifts.append({**item, "attempt": run.attempt + 1, "again": True})
        try:
            items += self._scan(ctx, mine, today)
        except LookupUnavailable as error:  # 고르던 계획은 캘린더 없이도 이어 간다
            log.error("일정 확인 실패 (%s)", type(error).__name__)

        with self.db() as session:
            runs = core_store.latest_runs(
                session, mine, [self.business_key(item) for item in items]
            )
        ready = gifts
        for item in items:
            last = runs.get(self.business_key(item))
            if last is None:
                ready.append(item)
            elif (
                # 답을 못 했거나 도구가 고장 났으면 다음 날 한 번씩 다시 묻는다
                last.status in (RunStatus.EXPIRED, RunStatus.FAILED)
                and last.attempt < MAX_ATTEMPTS
                and last.created_at.astimezone(SEOUL).date() < today
            ):
                ready.append({**item, "attempt": last.attempt + 1})
        return ready

    def _scan(self, ctx: PlatformContext, mine: UUID, today: date) -> list[dict]:
        config: OrganizerConfig = ctx.config
        days = rules.days_to_scan(today, config.lead_days)
        first = datetime.combine(days[0], time(), tzinfo=SEOUL)
        # 마지막 날이 토요일이면 일요일까지 봐야 빈 주말인지 안다
        last = datetime.combine(days[-1] + timedelta(days=2), time(), tzinfo=SEOUL)
        # [운동]처럼 요정이 만든 일정은 약속으로 보지 않는다
        events = [
            e
            for e in self.calendar().events(first, last)
            if not rules.is_tagged(e.title)
        ]
        found = []
        for day in days:
            for event in events:
                if event.start.astimezone(SEOUL).date() == day:
                    found.append(_item(f"event:{event.id}:{day}", day, event.id))
            if day.weekday() == 5 and not any(_covers(e, day) for e in events):
                found.append(_item(f"weekend:{day}", day, None))
        with self.db() as session:
            known = store.known_sources(session, mine, [i["source_key"] for i in found])
        return [item for item in found if item["source_key"] not in known]

    def business_key(self, item: dict) -> str:
        if item["stage"] == "scan":
            return f"scan:{item['source_key']}"
        return f"pick:{item['plan_id']}:{item['round']}"

    # ---------- 그래프 ----------

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        mine = UUID(ctx.installation_id)

        def classify(state: OrganizerState) -> dict:
            """일정 제목으로 종류를 나눈다. 허용된 세 값 밖의 답은 스키마가 막는다."""
            event_id = state["item"]["event_id"]
            if event_id is None:
                return {"kind": "weekend", "event_title": ""}
            event = self.calendar().event(event_id)
            if event is None or not event.title.strip():
                return {"kind": "", "event_title": ""}
            sorted_ = self.llm().extract(SORT_EVENT, event.title[:200], EventKind)
            kinds = {"friend": "friend", "anniversary": "gift", "other": ""}
            kind, title = kinds[sorted_.kind], event.title[:150]
            if kind == "gift":
                # 묻기 전에 적어 둔다. 그래야 답이 없어도 내일 다시 묻는다
                item = state["item"]
                with self.db() as session:
                    store.open_plan(
                        session,
                        mine,
                        item["source_key"],
                        kind=kind,
                        calendar_event_id=event_id,
                        event_title=title,
                        target_date=date.fromisoformat(item["date"]),
                        answer="gift",
                        status="deciding",
                        remind_on=self.now().date() + timedelta(days=1),
                    )
            return {"kind": kind, "event_title": title}

        def resume(state: OrganizerState) -> dict:
            """알릴 날이 된 선물. 그 사이 일정이 없어졌거나 옮겨졌으면 끝낸다."""
            plan = find(state)
            event = self.calendar().event(plan.calendar_event_id or "")
            if (
                event is None
                or event.start.astimezone(SEOUL).date() != plan.target_date
            ):
                self._move(plan, "stopped")
                return {"kind": ""}
            return {"kind": plan.kind, "event_title": plan.event_title}

        def find(state: OrganizerState) -> OrganizerPlan:
            item = state["item"]
            with self.db() as session:
                plan = (
                    store.find_plan(session, mine, item["source_key"])
                    if item["stage"] == "scan"
                    else store.get_plan(session, mine, UUID(item["plan_id"]))
                )
            if plan is None or plan.status not in ("deciding", "recommending"):
                raise RejectedError("없거나 이미 지나간 계획입니다")
            return plan

        def snooze(state: OrganizerState) -> dict:
            self._snooze(find(state))
            return {}

        def ask_first(state: OrganizerState) -> dict:
            choice = ctx.request_approval(self.approval_card(state))
            answers = FIRST.get(state["kind"])
            return {
                "answer": answers[choice or ""] if answers else "gift",
                "choice": choice or "",
            }

        def open_plan(state: OrganizerState) -> dict:
            item = state["item"]
            with self.db() as session:
                waiting = store.find_plan(session, mine, item["source_key"])
            if waiting is not None and waiting.status == "deciding":
                self._move(waiting, "asking")  # 선물은 classify가 적어 두었다
                return {}
            with self.db() as session:
                store.open_plan(
                    session,
                    mine,
                    item["source_key"],
                    kind=state["kind"],
                    calendar_event_id=item["event_id"],
                    event_title=state["event_title"],
                    target_date=date.fromisoformat(item["date"]),
                    answer=state["answer"],
                    # 빈 주말은 더 물을 것이 없어 바로 추천한다
                    status="recommending" if state["kind"] == "weekend" else "asking",
                )
            return {}

        def recommend(state: OrganizerState) -> dict:
            plan_id, round_ = UUID(state["item"]["plan_id"]), state["item"]["round"]
            with self.db() as session:
                plan = store.get_plan(session, mine, plan_id)
                if plan is None:
                    raise RejectedError("없는 계획입니다")
                before = store.seen(session, plan_id)
            titles = {c.title for c in before if c.round < round_}
            last = _last_search(plan, round_)
            shown = {
                "kind": plan.kind,
                "event_title": plan.event_title,
                "answer": plan.answer,
                "last_search": last,
            }
            # 이 회차에 이미 찾은 것이 있으면 그대로 다시 보여 준다. 새로 찾으면
            # 저장된 것과 화면이 달라져 고르지 않은 것이 남는다
            if again := [c for c in before if c.round == round_]:
                return {**shown, "candidates": [_shown(c) for c in again]}
            # 모임 식사와 빈 주말은 시트가 첫 필터다. 선물은 시트를 보지 않는다
            found = [] if plan.kind == "gift" else self._from_sheet(ctx, plan, titles)
            if not found and plan.answer == "meal":  # 웹 검색 전에 음식관광 DB
                found = self._nearby(plan, titles)
            if not found and round_ - plan.terms_round < MAX_SEARCH_ROUND:
                found = self._search(plan, titles)
            with self.db() as session:
                store.save_candidates(session, plan_id, round_, found)
            candidates = [
                {k: v for k, v in c.items() if k != "interest_id"} for c in found
            ]
            return {**shown, "candidates": candidates}

        def choose(state: OrganizerState) -> dict:
            return {"choice": ctx.request_approval(self.approval_card(state)) or REROLL}

        def next_round(state: OrganizerState) -> dict:
            new = "asking" if state["choice"] == NEW_TERMS else "recommending"
            self._move(find(state), new, round=state["item"]["round"] + 1)
            return {}

        def keep(state: OrganizerState) -> dict:
            item, seq = state["item"], int(state["choice"].split(".")[0])
            plan_id = UUID(item["plan_id"])
            with self.db() as session:
                store.select_candidate(session, plan_id, item["round"], seq)
                plan = store.get_plan(session, mine, plan_id)
                chosen = store.selected(session, plan_id)
            if plan is None or chosen is None:
                raise RejectedError("고른 후보가 없습니다")
            if plan.kind == "friend":
                title = f"{plan.event_title} · {chosen.title}"
                self._hand_over(ctx, plan, title, _note(chosen))
            else:
                self._move(plan, "timing" if plan.kind == "weekend" else "preparing")
            return {}

        graph = StateGraph(OrganizerState)
        graph.add_node("classify", classify)
        graph.add_node("resume", resume)
        graph.add_node("ask_first", ask_first)
        graph.add_node("snooze", snooze)
        graph.add_node("open_plan", open_plan)
        graph.add_node("recommend", recommend)
        graph.add_node("choose", choose)
        graph.add_node("next_round", next_round)
        graph.add_node("keep", keep)
        graph.add_conditional_edges(
            START,
            lambda state: (
                "resume"
                if state["item"].get("again")
                else "classify"
                if state["item"]["stage"] == "scan"
                else "recommend"
            ),
            ["resume", "classify", "recommend"],
        )
        graph.add_conditional_edges(
            "resume",
            lambda state: (
                END
                if not state["kind"]
                else "ask_first"
                if state["item"]["stage"] == "scan"
                else "recommend"
            ),
            ["ask_first", "recommend", END],
        )
        graph.add_conditional_edges(
            "classify",
            lambda state: "ask" if state["kind"] else "none",
            {"ask": "ask_first", "none": END},
        )
        graph.add_conditional_edges(
            "ask_first",
            lambda state: "snooze" if state["choice"] == LATER else "open_plan",
            ["snooze", "open_plan"],
        )
        graph.add_edge("open_plan", END)
        graph.add_edge("recommend", "choose")
        graph.add_conditional_edges(
            "choose",
            lambda state: (
                "next_round"
                if state["choice"] in (REROLL, OTHER_GIFT, NEW_TERMS)
                else "snooze"
                if state["choice"] == LATER
                else "keep"
            ),
            ["next_round", "snooze", "keep"],
        )
        graph.add_edge("snooze", END)
        graph.add_edge("next_round", END)
        graph.add_edge("keep", END)
        return graph

    def _sync(self, ctx: PlatformContext, mine: UUID) -> set[str] | None:
        """시트를 읽어 관심 목록을 새로 고치고, 지금 시트에 있는 줄의 지문을 돌려준다.

        못 읽으면 None을 돌려주고 전에 읽어 둔 것을 쓴다.
        """
        try:
            rows = self.sheet().rows(ctx.config.interest_tab or self.interest_tab())
        except LookupUnavailable:
            with self.db() as session:
                if not store.list_interests(session, mine):
                    raise
            log.warning("구글시트를 읽지 못해 저장해 둔 목록을 씁니다")
            return None
        found = [i for row in rows if (i := rules.read_interest(row))]
        with self.db() as session:
            store.save_interests(session, mine, found)
        return {interest.sheet_key for interest in found}

    def _from_sheet(
        self, ctx: PlatformContext, plan: OrganizerPlan, titles: set[str]
    ) -> list[dict]:
        """시트(관심 목록)에서 조건에 맞는 것을 고른다. 없으면 빈 목록."""
        mine = UUID(ctx.installation_id)
        current = self._sync(ctx, mine)
        with self.db() as session:
            interests = store.list_interests(session, mine)
        fresh = [
            i
            for i in interests
            if i.title not in titles
            and (current is None or i.sheet_key in current)
            and rules.open_during(i.note, plan.target_date, _last_day(plan))
            and rules.fits(i.kind, i.price_won, plan.answer, plan.budget_won)
        ][:MAX_LISTED]
        return self._choose(plan, fresh) if fresh else []

    def _choose(
        self, plan: OrganizerPlan, fresh: list, where: str = "저장해 둔 목록"
    ) -> list[dict]:
        listed = "\n".join(
            f"{n}. {i.title} | 종류 {i.kind} | 위치 {i.place or '모름'}"
            f" | 가격 {i.price_won or '모름'} | 정보 {i.note or '없음'}"
            for n, i in enumerate(fresh, start=1)
        )
        wish = f"{_wish(plan, WANT)}\n목록 설명: {where}"

        def check(answer: Picks) -> str | None:
            numbers = [p.number for p in answer.picks]
            allowed = set(range(1, len(fresh) + 1))
            if len(set(numbers)) != len(numbers) or not set(numbers) <= allowed:
                return "목록에 있는 number만 한 번씩 쓰세요."
            return None

        answer = self.llm().extract(
            PICK, f"{wish}\n\n목록:\n{listed}", Picks, check=check
        )
        return [
            {
                "interest_id": getattr(fresh[p.number - 1], "id", None),
                "title": fresh[p.number - 1].title,
                "place": fresh[p.number - 1].place,
                "url": fresh[p.number - 1].source_url,
                "supplies": list(fresh[p.number - 1].supplies),
                "reason": p.reason,
            }
            for p in answer.picks
        ]

    def _nearby(self, plan: OrganizerPlan, titles: set[str]) -> list[dict]:
        """음식관광 DB에서 옮겨 둔 서울 식당 중에 고른다. 가격과 주소는 LLM이 적지 않는다."""
        near: dict[str, rules.Interest] = {}
        with self.db() as session:
            for p in store.find_places(
                session, places.area_terms(plan.area), plan.budget_won
            ):
                # 이름이 같은 체인점은 가장 가까운 곳만 둔다
                if p.name in titles or p.name in near or len(near) == MAX_LISTED:
                    continue
                menu = places.menu_line(p.menus, plan.budget_won)
                near[p.name] = rules.Interest(
                    sheet_key="",
                    kind="restaurant",
                    title=p.name,
                    place=p.address,
                    price_won=p.price_won,
                    source_url=places.map_link(p.name, p.address),
                    note=" / ".join(part for part in (menu, p.hours) if part),
                )
        if not near:
            return []
        found = self._choose(
            plan,
            list(near.values()),
            where="위 동네 안이거나 가까운 곳. 카페나 술집보다 밥집을 고른다",
        )
        return [
            {
                **c,
                "reason": f"{c['reason']} [{near[c['title']].note}] ({FOOD_DB})",
            }
            for c in found
        ]

    def _search(self, plan: OrganizerPlan, titles: set[str]) -> list[dict]:
        """LLM 웹 검색으로 후보를 찾는다. 링크와 예산은 코드가 다시 거른다.

        검색이 안 되면 빈 목록을 돌려주고, 카드는 "찾지 못했어요"를 보여 준다.
        """
        asked = (
            f"{_wish(plan, SEARCH_WANT)}\n"
            f"이미 본 것: {', '.join(sorted(titles)) or '없음'}"
        )
        try:
            answer = self.llm().extract(SEARCH, asked, Search, web_search=True)
        except (RetryableError, RejectedError) as error:
            log.warning("웹 검색 추천 실패: %s", type(error).__name__)
            return []
        found = []
        for f in answer.found:
            title = f.title.strip()
            if not title or title in titles:
                continue
            won = None if (f.price_won or 0) < 0 else f.price_won  # 음수는 모르는 값
            if plan.budget_won and won and won > plan.budget_won:
                continue  # 예산은 LLM 말을 믿지 않고 여기서 다시 본다
            url = rules.safe_url(f.url.strip())
            if not url and plan.kind == "gift":
                url = rules.shop_link(title)
            price = f" · 약 {won:,}원" if won else ""
            if plan.budget_won and won is None:  # 예산 안인지 모른다
                price = " · 가격 미확인"
            found.append(
                {
                    "interest_id": None,
                    "title": title[:60],
                    "place": "집" if plan.answer == "home" else f.place.strip()[:200],
                    "url": url,
                    "supplies": [s.strip()[:50] for s in f.supplies if s.strip()],
                    "reason": f"{f.reason.strip()}{price} (웹 검색)",
                }
            )
        return found

    # ---------- 화면에 보여 줄 것 ----------

    def approval_card(self, state: OrganizerState) -> ApprovalCard:
        if state["item"]["stage"] == "scan":
            return self._first_card(state)
        found = state["candidates"]
        gift = state["kind"] == "gift"
        if gift:
            # 이 조건으로 더 찾지 않으면 종류와 예산을 새로 받는다
            more = [] if state.get("last_search") else [OTHER_GIFT]
            if not found or not more:
                more.append(NEW_TERMS)
            more += self._later(state)
        if gift and not found:
            return ApprovalCard(
                title=f"🎁 어울리는 선물을 찾지 못했어요 · {state['event_title']}",
                summary=["웹에서 종류와 예산에 맞는 선물을 찾지 못했어요"],
                planned=["다시 찾거나, 종류와 예산을 바꿀 수 있어요"],
                approve_label="고르기",
                reject_label=NO_GIFT,
                choices=more,
            )
        if not found:
            return ApprovalCard(
                title="어울리는 것을 찾지 못했어요",
                summary=["저장한 목록과 웹 검색 모두에서 맞는 것을 찾지 못했어요"],
                planned=["조건을 바꾸지 않고 한 번 더 찾아봐요"],
                approve_label="다시 찾아보기",
                reject_label="이번엔 그만할래요",
            )
        lines = []
        for n, c in enumerate(found, start=1):
            where = f" ({c['place']})" if c["place"] else ""
            lines.append(f"{n}. {c['title']}{where} - {c['reason']} {c['url']}".strip())
        if any(FOOD_DB in c["reason"] for c in found):
            lines.append(
                "가격과 영업 여부는 달라졌을 수 있어요. 가기 전에 확인해 주세요"
            )
        return ApprovalCard(
            title=f"추천이에요 · {state['event_title'] or '빈 주말'}",
            summary=lines,
            planned=["고르면 다음 단계로 가요. 캘린더는 아직 바뀌지 않아요"],
            approve_label="고르기",
            reject_label=NO_GIFT if gift else "이번엔 그만할래요",
            choices=[f"{n}. {c['title']}"[:75] for n, c in enumerate(found, start=1)]
            + (more if gift else [REROLL]),
        )

    def _later(self, state: OrganizerState) -> list[str]:
        """전날에는 다시 알릴 날이 없어 미루는 버튼을 빼고 보여 준다."""
        day = state["item"].get("date")
        return [LATER] if day and self._can_wait(date.fromisoformat(day)) else []

    def _first_card(self, state: OrganizerState) -> ApprovalCard:
        day = f"{date.fromisoformat(state['item']['date']):%m월 %d일}"
        planned = ["답에 맞춰 준비를 시작해요. 캘린더는 아직 바뀌지 않아요"]
        if state["kind"] == "gift":
            return ApprovalCard(
                title=f"🎁 {day} {state['event_title']}",
                summary=["선물을 준비할까요?"],
                planned=planned,
                approve_label="고르기",
                reject_label=NO_GIFT,
                choices=[READY, *self._later(state)],
            )
        friend = state["kind"] == "friend"
        return ApprovalCard(
            title=f"👭 {day} {state['event_title']}"
            if friend
            else f"🌿 {day} 주말이 비어 있어요",
            summary=["어떤 계획인가요?" if friend else "어떻게 보내고 싶나요?"],
            planned=planned,
            approve_label="고르기",
            reject_label="이번엔 그만할래요" if friend else "비워 둘래요",
            choices=list(FIRST[state["kind"]]),
        )

    def questions(self, ctx: PlatformContext) -> list[Question]:
        mine = UUID(ctx.installation_id)
        found = []
        with self.db() as session:
            plans = store.list_plans(
                session, mine, self.now().date(), "asking", "timing", "preparing"
            )
            for plan in plans:
                chosen = store.selected(session, plan.id)
                if plan.kind != "gift":
                    found.append(_question(plan, chosen))
                    continue
                day = rules.asked_day(
                    self.now(), _remind_on(plan), plan.target_date, plan.snoozed
                )
                if day is not None:  # 미뤄 둔 것은 알릴 날까지 묻지 않는다
                    later = self._can_wait(plan.target_date)
                    found.append(_gift_question(plan, chosen, day, later))
        return found

    def overview(self, ctx: PlatformContext) -> list[str]:
        words = {
            "deciding": "선물을 준비할지 답을 기다려요",
            "asking": "답을 기다려요",
            "recommending": "추천하는 중",
            "timing": "시간을 정해 주세요",
            "preparing": "선물 준비 중",
            "handed": "캘린더 요정에게 맡겼어요",
        }
        with self.db() as session:
            plans = store.list_plans(
                session, UUID(ctx.installation_id), self.now().date(), *words
            )
            said = {}
            for p in plans:
                if p.snoozed and p.remind_on and p.remind_on > self.now().date():
                    said[p.id] = f"{p.remind_on:%m/%d}에 다시 알려 드려요"
            return [
                f"{p.target_date:%m/%d} {p.event_title or '빈 주말'}:"
                f" {said.get(p.id, words[p.status])}"
                for p in plans
            ] or ["챙기고 있는 계획이 없어요"]

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        return {}  # 외부에 직접 쓰지 않는다


def _plan_item(plan: OrganizerPlan) -> dict:
    """진행 중인 계획을 실행할 대상으로 바꾼다."""
    if plan.status == "deciding":
        return _item(plan.source_key, plan.target_date, plan.calendar_event_id)
    return {
        "stage": "pick",
        "plan_id": str(plan.id),
        "round": plan.round,
        "date": plan.target_date.isoformat(),
    }


def _remind_on(plan: OrganizerPlan) -> date:
    """다시 물을 날. 이 칸이 생기기 전의 계획은 만든 다음 날로 본다."""
    return plan.remind_on or plan.created_at.astimezone(SEOUL).date() + timedelta(1)


def _ask_again(plan: OrganizerPlan, run: Run, today: date) -> bool:
    """멈춘 선물 카드를 오늘 다시 올릴지. 하루 한 번, 일정 전날까지만 묻는다."""
    if today >= plan.target_date:
        return False
    if run.status in (RunStatus.EXPIRED, RunStatus.FAILED):  # 답이 없었거나 고장
        return run.created_at.astimezone(SEOUL).date() < today
    # 미루면 실행은 성공으로 끝나고 계획은 그 단계에 남는다
    return run.status == RunStatus.SUCCEEDED and _remind_on(plan) <= today


def _last_search(plan: OrganizerPlan, round_: int) -> bool:
    return round_ - plan.terms_round >= MAX_SEARCH_ROUND - 1


def _reroll_to(plan: OrganizerPlan) -> str:
    """다른 선물을 찾을 단계. 이 조건으로 다 찾아봤으면 조건부터 다시 묻는다."""
    return "asking" if _last_search(plan, plan.round) else "recommending"


def _shown(candidate) -> dict:
    names = ("title", "place", "url", "supplies", "reason")
    return {name: getattr(candidate, name) for name in names}


def _gift_question(plan: OrganizerPlan, chosen, day: date, later: bool) -> Question:
    """선물 질문. 회차와 날이 바뀌면 새 카드로 올라온다."""
    question = _question(plan, chosen)
    question.id += f":{plan.round}-{day}"
    options = {}
    if plan.status == "preparing":
        options = {"ready": "선물 준비 완료", "other": OTHER_GIFT}
    if later:
        options["later"] = LATER
    question.options = {**options, "stop": NO_GIFT}
    return question


def _question(plan: OrganizerPlan, chosen) -> Question:
    key = f"plan:{plan.id}:{plan.status}"
    title = f"{plan.target_date:%m월 %d일} {plan.event_title or '빈 주말'}"
    if plan.status == "asking":
        if plan.answer == "other":
            fields = {"note": "어떤 계획인가요? (예: 한강 피크닉)"}
        elif plan.answer == "meal":
            fields = {"area": "동네 (예: 을지로)", "budget": "1인 예산 (예: 3만)"}
        else:
            fields = {
                "category": "선물 종류 (예: 향수, 주방용품)",
                "budget": "예산 (예: 5만)",
            }
        return Question(key, title, ["조금만 더 알려 주세요"], dict(STOP), fields)
    lines = [f"고른 것: {chosen.title}"] if chosen else []
    if plan.status == "timing":
        if chosen:
            lines += [f"준비물: {s} {rules.shop_link(s)}" for s in chosen.supplies]
        fields = {
            "day": "요일 (토 또는 일)",
            "start": "시작 시각 (예: 14:00)",
            "hours": "몇 시간 (예: 2)",
        }
        return Question(key, title, [*lines, "언제 할까요?"], dict(STOP), fields)
    if chosen:
        lines.append(f"구매: {chosen.url or rules.shop_link(chosen.title)}")
    lines.append("결제는 직접 해 주세요. 준비가 끝나면 눌러 주세요")
    return Question(key, title, lines, {"ready": "선물 준비 완료", **STOP})


def _read_question(value: Any) -> tuple[UUID, str]:
    try:
        # 선물 질문은 뒤에 회차와 날이 더 붙는다
        kind, plan_id, step = value.split(":")[:3]
        if kind != "plan":
            raise ValueError
        return UUID(plan_id), step
    except (AttributeError, ValueError):
        raise InvalidInput("없는 질문이에요") from None


def _item(source_key: str, day: date, event_id: str | None) -> dict:
    return {
        "stage": "scan",
        "source_key": source_key,
        "date": day.isoformat(),
        "event_id": event_id,
    }


def _covers(event: Event, saturday: date) -> bool:
    start = datetime.combine(saturday, time(), tzinfo=SEOUL)
    return event.start < start + timedelta(days=2) and event.end > start


def _note(chosen) -> str:
    """Discord 카드에 덧붙일 글."""
    lines = [chosen.place, chosen.reason, chosen.url]
    if chosen.supplies:
        lines.append("준비물: " + ", ".join(chosen.supplies))
    return "\n".join(line for line in lines if line)


def _last_day(plan: OrganizerPlan) -> date:
    """주말이면 일요일까지 본다."""
    return plan.target_date + timedelta(days=1 if plan.kind == "weekend" else 0)


def _wish(plan: OrganizerPlan, want: dict[str, str]) -> str:
    """LLM에 넘길 조건. 받는 사람 이름 같은 일정 제목은 넣지 않는다."""
    day = "토·일" if plan.kind == "weekend" else DAYS[plan.target_date.weekday()]
    return (
        f"찾는 것: {want[plan.answer]}\n"
        f"가는 날: {plan.target_date}({day})\n"
        f"동네: {plan.area or '상관없음'}\n"
        f"선물 종류: {plan.category or '-'}\n"
        f"예산(원): {plan.budget_won or '상관없음'}"
    )


def _env_tab() -> str:
    return os.environ.get("GOOGLE_SHEET_INTEREST_TAB") or "관심목록"
