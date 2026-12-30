"""핏 글로비의 기록 접수, 추출, 운동 제안."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from typing import TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.discord import Discord, open_discord
from globee.adapters.google_calendar import GoogleCalendar, open_calendar
from globee.adapters.llm import OpenAILLM, open_llm
from globee.adapters.open_meteo import OpenMeteo, open_meteo
from globee.agents.workout import followup, proposal, rules
from globee.agents.workout.body import BodyMetrics
from globee.agents.workout.catalog import CURATED_EXERCISES
from globee.agents.workout.config import WorkoutConfig
from globee.agents.workout.models import (
    WorkoutBodyMetric,
    WorkoutExercise,
    WorkoutLog,
    WorkoutQuestion,
    WorkoutSessionItem,
)
from globee.agents.workout.prompts import READ_LOG, log_input
from globee.agents.workout.schema import SELECTED_EXERCISES, ParsedLog, only_known
from globee.core import store as core_store
from globee.core.contract import Action, ApprovalCard, PlatformContext, Question, Step
from globee.core.db import transaction
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError
from globee.core.models import AgentInstallation
from globee.core.states import RunStatus

SEOUL = ZoneInfo("Asia/Seoul")
MAX_TEXT = 200  # 기록 원문 최대 글자 수 (앞뒤 공백 제외)
MAX_PAST_DAYS = 14  # 이보다 오래된 날짜의 기록은 받지 않는다
MAX_KEY = 100  # input_key 최대 글자 수
MAX_ATTEMPTS = 2  # 기록 하나를 나눠 보는 실행 횟수. 넘으면 확인 필요로 둔다
MAX_LOGS = 30  # 화면에 보여 주는 최근 기록 수
ASK_DAYS = 1  # 물어본 다음 날까지만 묻고, 그 뒤에는 조용히 내린다


class WorkoutState(TypedDict, total=False):
    item: dict  # 기록 ID 또는 제안 날짜. 원문은 상태에 넣지 않는다
    plan: dict | None
    choice: str | None


def seoul_today() -> date:
    return datetime.now(SEOUL).date()


class WorkoutAgent:
    body_metrics = BodyMetrics()
    name = "workout"
    title = "핏 글로비"
    schedule: str | None = "30 6 * * *"  # 매일 06:30
    # 운동 직후에 빠진 것을 물으려면 바로 나눠야 한다. 실패한 것은 06:30에 다시 한다
    run_on_accept = True
    config_model: type[BaseModel] = WorkoutConfig
    notices: dict[RunStatus, str] = {
        RunStatus.SKIPPED: "",  # 기록을 나눈 실행은 승인 없이 끝난다. 알릴 것이 없다
        RunStatus.SUCCEEDED: "",  # 루틴 카드가 결과를 전달한다
    }

    def __init__(
        self,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        today: Callable[[], date] = seoul_today,
        llm: Callable[[], OpenAILLM] = open_llm,
        calendar: Callable[[], GoogleCalendar] = open_calendar,
        discord: Callable[[str], Discord] = open_discord,
        now: Callable[[], datetime] = lambda: datetime.now(SEOUL),
        weather: Callable[[], OpenMeteo] = open_meteo,
    ) -> None:
        self.db = db
        self.llm = llm
        self.calendar = calendar
        self.discord = discord
        self.now = now
        self.weather = weather
        self.today = today  # 테스트에서 날짜를 고정할 수 있게 받는다

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        """운동 기록을 검증해 pending으로 저장하고 기록 ID를 돌려준다.

        같은 input_key로 다시 보내면 새로 만들지 않고 처음 기록의 ID를 돌려준다.
        질문의 답이면 그 기록에 채운다. 오류 메시지에는 사용자가 쓴 글을 넣지 않는다.
        """
        if "question" in payload:
            return self._answer(UUID(ctx.installation_id), payload)
        config: WorkoutConfig = ctx.config
        category = payload.get("category")
        if category not in config.split:
            raise InvalidInput("부위는 설정한 분할 중에서 골라 주세요")
        mode = payload.get("mode", "text")
        if mode not in ("text", "selected", "day"):
            raise InvalidInput("운동 기록 방법을 골라 주세요")
        text = _read_text(payload.get("text")) if mode == "text" else ""
        items = (
            _selected_items(payload.get("items"), category)
            if mode == "selected"
            else []
        )
        done_on = _read_day(payload.get("done_on"), self.today())
        input_key = payload.get("input_key")
        if (
            not isinstance(input_key, str)
            or not input_key.strip()
            or "\x00" in input_key
            or len(input_key) > MAX_KEY
        ):
            raise InvalidInput("저장 요청 키가 올바르지 않습니다")

        installation_id = UUID(ctx.installation_id)
        key = {"installation_id": installation_id, "input_key": input_key}
        with self.db() as session:
            if items:
                ids = {item["exercise_id"] for item in items}
                known = session.scalars(
                    select(WorkoutExercise.exercise_id).where(
                        WorkoutExercise.category == category,
                        WorkoutExercise.exercise_id.in_(ids),
                    )
                )
                if set(known) != ids:
                    raise InvalidInput("선택한 부위의 운동 목록에서 골라 주세요")
            log_id = session.scalar(
                insert(WorkoutLog)
                .values(
                    **key,
                    category=category,
                    raw_text=text,
                    done_on=done_on,
                    parse_status="pending" if mode == "text" else "ok",
                )
                .on_conflict_do_nothing(index_elements=list(key))
                .returning(WorkoutLog.id)
            )
            if log_id is None:
                log_id = session.scalar(select(WorkoutLog.id).filter_by(**key))
            elif items:
                _save_items(session, log_id, items)

        # 보상은 저장이 끝난 뒤 따로 시도한다. 재요청에도 같은 키를 써서 보상을 한 번만 지급한다.
        ctx.earn("workout_log", f"workout_log:{log_id}")
        return str(log_id)

    # ---------- 빠진 것 묻기 ----------

    def questions(self, ctx: PlatformContext) -> list[Question]:
        """아직 답하지 않은 질문. 기록 하나에 한 번만 묻는다."""
        with self.db() as session:
            rows = session.execute(
                select(WorkoutQuestion, WorkoutLog.category)
                .join(WorkoutLog, WorkoutLog.id == WorkoutQuestion.log_id)
                .where(
                    WorkoutQuestion.installation_id == UUID(ctx.installation_id),
                    WorkoutQuestion.status == "open",
                    WorkoutQuestion.asked_on >= self.today() - timedelta(days=ASK_DAYS),
                )
                .order_by(WorkoutLog.created_at, WorkoutLog.id)
            ).all()
            return [
                Question(
                    id=f"missing:{row.log_id}",
                    title=f"{category} 기록에서 빠진 것만 알려 주세요",
                    lines=["모르는 칸은 비워도 돼요."],
                    options={"skip": "건너뛰기"},
                    fields=followup.fields_to_ask(row.items),
                )
                for row, category in rows
            ]

    def view(self, ctx: PlatformContext, query: dict[str, str]) -> dict:
        """운동 선택 목록, 최근 기록, 저장 직후 추출 상태 중 하나를 돌려준다."""
        if query.get("logs") == "recent":
            return {"logs": self._recent_logs(UUID(ctx.installation_id))}
        if "category" in query:
            category = query["category"]
            if category not in ctx.config.split:
                raise InvalidInput("부위는 설정한 분할 중에서 골라 주세요")
            catalog = CURATED_EXERCISES[category]
            with self.db() as session:
                available = set(
                    session.scalars(
                        select(WorkoutExercise.exercise_id).where(
                            WorkoutExercise.category == category,
                            WorkoutExercise.exercise_id.in_(catalog),
                        )
                    )
                )
            return {
                "exercises": [
                    {"id": exercise_id, "name": name}
                    for exercise_id, name in catalog.items()
                    if exercise_id in available
                ]
            }
        try:
            log_id = UUID(query.get("log_id", ""))
        except ValueError:
            raise InvalidInput("운동 기록 번호를 확인해 주세요") from None
        with self.db() as session:
            status = session.scalar(
                select(WorkoutLog.parse_status).where(
                    WorkoutLog.id == log_id,
                    WorkoutLog.installation_id == UUID(ctx.installation_id),
                )
            )
        if status is None:
            raise InvalidInput("확인할 운동 기록이 없어요")
        return {"parse_status": status}

    def _recent_logs(self, mine: UUID) -> list[dict]:
        """최근 운동 기록. 적은 글은 빼고 나눈 운동만 준다."""
        with self.db() as session:
            logs = session.scalars(
                select(WorkoutLog)
                .where(WorkoutLog.installation_id == mine)
                .order_by(WorkoutLog.done_on.desc(), WorkoutLog.created_at.desc())
                .limit(MAX_LOGS)
            ).all()
            rows = session.execute(
                select(WorkoutSessionItem, WorkoutExercise)
                .join(
                    WorkoutExercise,
                    WorkoutExercise.exercise_id == WorkoutSessionItem.exercise_id,
                )
                .where(WorkoutSessionItem.log_id.in_([log.id for log in logs]))
                .order_by(WorkoutSessionItem.id)
            ).all()
            lines: dict[UUID, list[str]] = {}
            for item, exercise in rows:
                line = proposal.routine_line(item, exercise)
                lines.setdefault(item.log_id, []).append(line)
            return [
                {
                    "id": str(log.id),
                    "category": log.category,
                    "done_on": log.done_on.isoformat(),
                    "items": lines.get(log.id, []),
                }
                for log in logs
            ]

    def overview(self, ctx: PlatformContext) -> list[str]:
        today = self.today()
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            installation = session.get_one(AgentInstallation, mine)
            active = installation.reenabled_at or installation.installed_at
            start = rules.week_start(today, active.astimezone(SEOUL).date())
            days = session.scalars(
                select(WorkoutLog.done_on)
                .where(
                    WorkoutLog.installation_id == mine,
                    WorkoutLog.done_on.between(start, today),
                )
                .distinct()
            ).all()
        return [f"이번 주 운동 {len(days)}일 (목표 {ctx.config.weekly_goal}일)"]

    def _answer(self, mine: UUID, payload: dict) -> str:
        """빠진 것을 채우거나 건너뛴다. 어느 쪽이든 다시 묻지 않는다."""
        try:
            kind, _, found = str(payload["question"]).partition(":")
            log_id = UUID(found) if kind == "missing" else None
        except ValueError:
            log_id = None
        with self.db() as session:
            row = session.scalar(
                select(WorkoutQuestion)
                .where(
                    WorkoutQuestion.log_id == log_id,
                    WorkoutQuestion.installation_id == mine,
                    WorkoutQuestion.status == "open",
                )
                .with_for_update()  # 두 번 눌러도 한 번만 채운다
            )
            if row is None:
                raise InvalidInput("이미 끝난 질문이에요")
            answer = payload.get("answer")
            if answer == "skip":
                row.status = "skipped"
            elif answer == "written":
                items = followup.fill(row.items, payload.get("fields"))
                _save_items(session, row.log_id, items)
                row.items = items
                row.status = "answered"
            else:
                raise InvalidInput("고를 수 없는 답이에요")
            session.flush()
        return str(log_id)

    # ---------- 기록 나누기 ----------

    def erase(self, ctx: PlatformContext) -> None:
        """이 설치의 운동 기록, 질문, 몸 기록을 지운다. 운동 종류 목록은 남는다."""
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            session.execute(
                delete(WorkoutQuestion).where(WorkoutQuestion.installation_id == mine)
            )
            logs = select(WorkoutLog.id).where(WorkoutLog.installation_id == mine)
            session.execute(
                delete(WorkoutSessionItem).where(WorkoutSessionItem.log_id.in_(logs))
            )
            session.execute(
                delete(WorkoutLog).where(WorkoutLog.installation_id == mine)
            )
            session.execute(
                delete(WorkoutBodyMetric).where(
                    WorkoutBodyMetric.installation_id == mine
                )
            )

    def collect(self, ctx: PlatformContext) -> list[dict]:
        """아직 나누지 않은 기록. 거듭 실패한 기록은 확인 필요로 두고 그만한다."""
        mine = UUID(ctx.installation_id)
        has_exercises = (
            select(WorkoutExercise.exercise_id)
            .where(WorkoutExercise.category == WorkoutLog.category)
            .exists()
        )
        with self.db() as session:
            logs = session.scalars(
                select(WorkoutLog)
                .where(
                    WorkoutLog.installation_id == mine,
                    WorkoutLog.parse_status == "pending",
                    has_exercises,
                )
                .order_by(WorkoutLog.created_at, WorkoutLog.id)
            ).all()
            if not logs:
                return []
            items: list[dict] = [{"log_id": str(row.id)} for row in logs]
            runs = core_store.latest_runs(
                session, mine, [self.business_key(item) for item in items]
            )
            ready = []
            for row, item in zip(logs, items, strict=True):
                last = runs.get(self.business_key(item))
                if last is None:
                    ready.append(item)
                elif last.status != RunStatus.FAILED:
                    continue  # 지금 나누는 중이다
                elif last.attempt < MAX_ATTEMPTS:
                    ready.append({**item, "attempt": last.attempt + 1})
                else:
                    row.parse_status = "needs_review"
            session.flush()
        return ready

    def collect_scheduled(self, ctx: PlatformContext) -> list[dict]:
        return [*self.collect(ctx), {"proposal_day": self.today().isoformat()}]

    def collect_requested(self, ctx: PlatformContext) -> dict:
        return {"proposal_day": self.today().isoformat(), "requested": True}

    def requested_says(
        self, status: RunStatus, existing: bool, *, web: bool = False
    ) -> str:
        """바로 추천을 요청한 사람에게 할 말. Discord와 웹이 같이 쓴다."""
        if status == RunStatus.WAITING_APPROVAL:
            if existing:
                card = "승인 카드를" if web else "채널의 카드를"
                return f"이미 승인 대기 중인 운동 제안이 있어요. {card} 확인해 주세요."
            if web:
                return "추천을 준비했어요. 승인 카드를 확인해 주세요."
            return "추천을 준비했어요. 채널에 승인 카드를 올릴게요."
        if status == RunStatus.SKIPPED:
            return "오늘이나 내일 운동할 수 있는 빈 시간을 찾지 못했어요."
        if status in (RunStatus.SUCCEEDED, RunStatus.REJECTED, RunStatus.EXPIRED):
            return "오늘의 운동 제안은 이미 처리했어요."
        if status == RunStatus.MANUAL_REQUIRED:
            return "이전 제안의 결과를 먼저 확인해 주세요."
        if status == RunStatus.FAILED:
            return (
                "지금은 추천을 만들지 못했어요. 캘린더 연결을 확인한 뒤 "
                "다시 요청해 주세요. 바뀐 건 없어요."
            )
        return "운동 제안을 처리 중이에요. 잠시 뒤 다시 확인해 주세요."

    def business_key(self, item: dict) -> str:
        if "proposal_day" in item:
            return f"proposal:{item['proposal_day']}"
        return f"log:{item['log_id']}"

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        def extract(state: WorkoutState) -> dict:
            self._extract(UUID(ctx.installation_id), UUID(state["item"]["log_id"]))
            return {}

        def plan(state: WorkoutState) -> dict:
            return {
                "plan": self._proposal(
                    ctx,
                    date.fromisoformat(state["item"]["proposal_day"]),
                    requested=state["item"].get("requested", False),
                )
            }

        def approval(state: WorkoutState) -> dict:
            return {"choice": ctx.request_approval(self.approval_card(state))}

        def apply(state: WorkoutState) -> dict:
            found = state["plan"]
            assert found is not None
            if state.get("choice") in ("오늘은 가볍게", "가볍게"):
                found = found["light"]
            event = found["event"]
            if datetime.fromisoformat(event["start"]) <= self.now():
                raise RejectedError("제안한 운동 시각이 이미 지났어요")
            ctx.execute(
                [
                    Step("calendar.create_event", event),
                    Step("discord.post_message", {"content": found["routine"]}),
                ]
            )
            return {}

        graph = StateGraph(WorkoutState)
        graph.add_node("extract", extract)
        graph.add_node("plan", plan)
        graph.add_node("approval", approval)
        graph.add_node("apply", apply)
        graph.add_conditional_edges(
            START,
            lambda state: "extract" if "log_id" in state["item"] else "plan",
            ["extract", "plan"],
        )
        graph.add_conditional_edges(
            "plan",
            lambda state: "approval" if state["plan"] else END,
            ["approval", END],
        )
        graph.add_edge("approval", "apply")
        graph.add_edge("apply", END)
        graph.add_edge("extract", END)
        return graph

    def _extract(self, mine: UUID, log_id: UUID) -> None:
        """기록 하나를 운동별로 나눠 저장하고, 빠진 것이 있으면 질문을 만든다."""
        pending = select(WorkoutLog).where(
            WorkoutLog.id == log_id,
            WorkoutLog.installation_id == mine,
            WorkoutLog.parse_status == "pending",
        )
        with self.db() as session:
            row = session.scalar(pending)
            if row is None:
                return
            exercises = session.scalars(
                select(WorkoutExercise)
                .where(WorkoutExercise.category == row.category)
                .order_by(WorkoutExercise.exercise_id)
            ).all()
            names = {e.exercise_id: (e.aliases_ko or [e.name_en])[0] for e in exercises}
            text = log_input(row.category, row.raw_text, exercises)
        # DB를 잡아 둔 채로 LLM을 기다리지 않는다
        found = self.llm().extract(
            READ_LOG, text, ParsedLog, check=only_known(set(names))
        )
        items = [
            {**item.model_dump(), "name": names[item.exercise_id]}
            for item in found.items
        ]
        with self.db() as session:
            row = session.scalar(
                pending.with_for_update().execution_options(populate_existing=True)
            )
            if row is None:  # 그 사이 다른 실행이 끝냈다
                return
            _save_items(session, log_id, items)
            clear = items and not found.has_unknown
            row.parse_status = "ok" if clear else "needs_review"
            if followup.fields_to_ask(items):
                session.add(
                    WorkoutQuestion(
                        log_id=log_id,
                        installation_id=mine,
                        items=items,
                        asked_on=self.today(),
                    )
                )
            session.flush()

    def _proposal(
        self, ctx: PlatformContext, day: date, *, requested: bool = False
    ) -> dict | None:
        config: WorkoutConfig = ctx.config
        mine = UUID(ctx.installation_id)
        now = self.now().astimezone(SEOUL)
        if now.date() != day:
            return None
        with self.db() as session:
            installation = session.get_one(AgentInstallation, mine)
            records = session.execute(
                select(WorkoutLog.done_on, WorkoutLog.category).where(
                    WorkoutLog.installation_id == mine, WorkoutLog.done_on <= day
                )
            ).all()
            history = [(done, part) for done, part in records]
            active = installation.reenabled_at or installation.installed_at
            started_on = active.astimezone(SEOUL).date()
            nudge = rules.decide(
                day,
                (done for done, _ in history),
                config.weekly_goal,
                started_on,
            )
            if not requested and nudge == rules.Nudge.NONE:
                return None
            part = rules.pick_part(
                day, history, config.split, start=rules.week_start(day, started_on)
            )
            routine = _previous_routine(session, mine, part, day)

        minutes = 30 if part == "유산소" else 60
        slot = proposal.first_slot(
            now, config, timedelta(minutes=minutes), self.calendar().busy
        )
        if slot is None:
            return None
        start, end = slot
        try:
            forecast = self.weather().forecast(config.lat, config.lon, start, end)
        except LookupUnavailable:
            forecast = None
        place, weather_reason = proposal.workout_place(part, config, forecast)
        place_line = f"{place} · {weather_reason}"
        if forecast is not None:
            place_line += " (예보: Open-Meteo)"
        if place == "집":
            routine = proposal.home_routine(part)
        reason = (
            "사흘 이상 운동 기록이 없어요."
            if nudge == rules.Nudge.GAP
            else "이번 주 운동 목표까지 남은 날이 얼마 없어요."
        )

        if requested:
            reason = "요청하신 운동 루틴이에요."

        def variation(length: int, finish: datetime) -> dict:
            title = f"[운동] {part} {length}분"
            when = f"{start:%m/%d %H:%M}~{finish:%H:%M} (한국 시각)"
            return {
                "event": {
                    "title": title,
                    "location": place,
                    "start": start.isoformat(),
                    "end": finish.isoformat(),
                },
                "when": when,
                "routine": f"🏋️ {title} · {when}\n{place_line}\n{routine}",
            }

        half = minutes // 2
        return {
            **variation(minutes, end),
            "reason": reason,
            "place_line": place_line,
            "light": variation(half, start + timedelta(minutes=half)),
        }

    def approval_card(self, state: WorkoutState) -> ApprovalCard:
        found = state["plan"]
        assert found is not None
        summary = [found["reason"], found["when"]]
        if place_line := found.get("place_line"):
            summary.append(place_line)
        if light := found.get("light"):
            summary.append(f"오늘은 가볍게: {light['when']}")
        return ApprovalCard(
            title=found["event"]["title"],
            summary=summary,
            planned=["캘린더 운동 일정 1개", "Discord 루틴 카드 1개"],
            approve_label="캘린더에 추가",
            reject_label="오늘은 패스",
            choices=["캘린더에 추가", "오늘은 가볍게"] if light else [],
        )

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        actions = [
            self.calendar().create_event_action(),
            self.discord(self.name).post_message_action(),
        ]
        return {action.name: action for action in actions}


def _previous_routine(session: Session, mine: UUID, part: str, day: date) -> str:
    latest = session.scalar(
        select(WorkoutLog.id)
        .where(
            WorkoutLog.installation_id == mine,
            WorkoutLog.category == part,
            WorkoutLog.done_on <= day,
            select(WorkoutSessionItem.id)
            .where(WorkoutSessionItem.log_id == WorkoutLog.id)
            .exists(),
        )
        .order_by(
            WorkoutLog.done_on.desc(), WorkoutLog.created_at.desc(), WorkoutLog.id
        )
        .limit(1)
    )
    rows = session.execute(
        select(WorkoutSessionItem, WorkoutExercise)
        .join(WorkoutExercise)
        .where(WorkoutSessionItem.log_id == latest)
        .order_by(WorkoutSessionItem.id)
        .limit(10)
    )
    lines = [proposal.routine_line(item, exercise) for item, exercise in rows]
    if not lines:
        return "이 부위에 저장된 지난 루틴이 없어요."
    return "지난 운동 기록\n" + "\n".join(lines)[:1500]


def _selected_items(value: object, category: str) -> list[dict]:
    try:
        items = SELECTED_EXERCISES.validate_python(value)
    except ValidationError:
        raise InvalidInput("운동과 세트·횟수 또는 시간을 확인해 주세요") from None
    for item in items:
        if category == "유산소":
            if item.minutes is None or any(
                v is not None for v in (item.sets, item.reps, item.weight_kg)
            ):
                raise InvalidInput("유산소 운동은 시간(분)을 넣어 주세요")
        elif item.sets is None or item.reps is None or item.minutes is not None:
            raise InvalidInput("운동마다 세트와 한 세트 횟수를 골라 주세요")
    return [item.model_dump() for item in items]


def _save_items(session: Session, log_id: UUID, items: list[dict]) -> None:
    """이 기록의 운동 줄을 통째로 바꾼다."""
    session.execute(
        delete(WorkoutSessionItem).where(WorkoutSessionItem.log_id == log_id)
    )
    keys = ("exercise_id", "sets", "reps", "weight_kg", "minutes")
    for item in items:
        if followup.can_save(item):
            session.add(
                WorkoutSessionItem(log_id=log_id, **{key: item[key] for key in keys})
            )


def _read_text(value: object) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise InvalidInput("운동 기록을 글로 적어 주세요")
    text = value.strip()
    if not 1 <= len(text) <= MAX_TEXT:
        raise InvalidInput(f"운동 기록은 1자 이상 {MAX_TEXT}자 이하로 적어 주세요")
    return text


def _read_day(value: object, today: date) -> date:
    if not isinstance(value, str):
        raise InvalidInput("운동한 날을 YYYY-MM-DD로 넣어 주세요")
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
    except ValueError:
        raise InvalidInput("운동한 날을 YYYY-MM-DD로 넣어 주세요") from None
    if day > today:
        raise InvalidInput("오늘 이후 날짜는 기록할 수 없습니다")
    if day < today - timedelta(days=MAX_PAST_DAYS):
        raise InvalidInput(f"{MAX_PAST_DAYS}일보다 오래된 기록은 넣을 수 없습니다")
    return day
