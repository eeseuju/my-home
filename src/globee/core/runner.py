"""실행을 시작하고, 승인을 기다리며 멈추고, 승인되면 이어서 실행한다."""

import json
import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from itertools import islice
from typing import cast
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from globee.core import outbox, settings, store
from globee.core.affinity import SEOUL, score
from globee.core.connections import in_globe, not_linked
from globee.core.contract import (
    SKIPPED,
    Action,
    Agent,
    AgentConfig,
    ApprovalCard,
    Asks,
    Handoff,
    HandoffTarget,
    PlatformContext,
    Question,
    Record,
    Step,
)
from globee.core.db import transaction
from globee.core.errors import (
    Busy,
    HandoffRefused,
    HandoffUnknown,
    InvalidInput,
    RejectedError,
    ResultUnknownError,
)
from globee.core.log import current_run
from globee.core.models import AgentInstallation, Run
from globee.core.states import InvalidTransition, RunStatus, is_final
from globee.core.toolcalls import (
    collect_calls,
    count_retries,
    current_node,
    summaries,
    without_lookups,
)

log = logging.getLogger(__name__)
S = RunStatus
# 마지막 변경이 이보다 오래된 실행은 도중에 꺼진 것으로 본다
STALE = timedelta(minutes=10)
# 정리 작업이 잠긴 줄을 기다리는 시간. 넘으면 그 줄은 다음 회차에 한다
LOCK_TIMEOUT = "5s"
# 사용자가 다시 실행할 수 있는 상태. 외부에 남은 것이 없는 것이 확실하다
RETRYABLE = {S.FAILED, S.COMPENSATED, S.EXPIRED}
# 끝난 실행의 멈춘 지점(글에서 나온 값이 남는다)을 지우기까지. retry가 읽는다
CHECKPOINT_TTL = timedelta(days=7)
MAX_RECORDS = 50  # 에이전트마다 보여 주는 기록 카드 수
_RECORDS = TypeAdapter(list[Record])
# 멈춘 지점을 지워도 되는 상태. MANUAL_REQUIRED는 사람이 확인해야 해서 남긴다
_PURGEABLE: list[RunStatus] = [s for s in S if is_final(s) and s != S.MANUAL_REQUIRED]


class AlreadyDecided(Exception):
    """이미 승인, 거절, 만료된 실행이다."""


class ResumeUnavailable(Exception):
    """멈춘 지점이 없어 이어 갈 수 없다. 거절은 할 수 있다."""


class NotRetryable(Exception):
    """다시 실행할 수 있는 상태가 아니다."""


class RetryUnavailable(Exception):
    """무엇을 실행했는지 남아 있지 않아 다시 실행할 수 없다."""


class NoView(Exception):
    """열어 볼 화면이 없는 에이전트다."""


class ViewUnavailable(Exception):
    """에이전트가 화면을 만들다가 실패했다."""


@dataclass
class _Journal:
    """승인 뒤 한 번의 재개에서 만든 것. ctx.execute를 여러 번 불러도 이어서 적는다."""

    made: dict[str, tuple[Action, str]] = field(default_factory=dict)  # 만든 순서
    clean: Exception | None = None  # 이 오류가 난 Step은 안 만들어진 것이 확실하다
    unsure: bool = False  # 만들었는지 모르는 것이 있다


@contextmanager
def _before_write(journal: _Journal):
    """이 안에서 난 오류는 아직 쓰기 전이라 만든 것이 없다."""
    try:
        yield
    except Exception as error:
        journal.clean = error
        raise


def _stopped_node(graph, config) -> str | None:
    """오류나 승인 요청으로 멈춘 노드. 알 수 없거나 여럿이면 None. 처리를 막지 않는다."""
    if graph is None:
        return None
    try:
        tasks = graph.get_state(config).tasks
        stopped = [task.name for task in tasks if task.error or task.interrupts]
    except Exception as error:
        log.error("멈춘 노드 확인 실패 (%s)", type(error).__name__)
        return None
    return stopped[0] if len(stopped) == 1 else None


def check_config(agent: Agent, config: dict) -> BaseModel:
    """설정을 검사한다. 오류에는 넣은 값을 빼고 칸 이름만 알려 준다."""
    try:
        return agent.config_model(**config)
    except ValidationError as error:
        names = {str(e["loc"][0]) for e in error.errors() if e["loc"]}
        where = ", ".join(sorted(names)) or "서로 맞지 않는 값이 있습니다"
    raise InvalidInput(f"설정을 확인해 주세요: {where}")


def _settings(agent: Agent, current: dict, change: dict) -> dict:
    """지금 설정에 바꿀 칸을 얹어 검사하고, 저장할 값을 돌려준다."""
    fields = agent.config_model.model_fields
    if not change.keys() <= fields.keys():
        raise InvalidInput("이 에이전트에 없는 설정입니다")
    # 코드에서 없어진 옛 칸은 버린다. 남아 있으면 새 값을 못 바꿀 수 있다
    kept = {key: v for key, v in current.items() if key in fields}
    checked = check_config(agent, kept | change)
    # 직접 정한 값만 저장한다. 나머지는 코드의 기본값을 따라간다
    return checked.model_dump(mode="json", exclude_unset=True)


def _check_records(records: list[Record]) -> list[Record]:
    """한 에이전트의 카드를 검사한다. 잘못된 카드가 전체 응답을 깨지 않게 여기서 멈춘다."""
    checked = _RECORDS.validate_python([asdict(record) for record in records])
    _RECORDS.dump_json(checked)  # JSON으로 보낼 수 없는 글자가 있으면 오류가 난다
    for record in checked:
        link = record.link
        # 화면에서 누르는 주소라 javascript: 같은 것을 막는다
        if link is not None and not link.lower().startswith(("http://", "https://")):
            raise ValueError("link는 http나 https만 됩니다")
    return checked


def _request_approval(card: ApprovalCard) -> str | None:
    return interrupt(asdict(card))["choice"]


# 승인 카드의 '할 일' 중 Discord에 올리는 줄. 요정의 문구는 이 말로 시작해야 한다
_DISCORD_LINE = re.compile(r"(discord|디스코드)\b", re.IGNORECASE)
_CALENDAR_LINE = re.compile(r"(Google Calendar|구글 캘린더|캘린더)(?=\b)")


class Runner:
    def __init__(
        self,
        agents: list[Agent],
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        checkpointer: BaseCheckpointSaver | None = None,
        send: outbox.Send | None = None,
        approval_base_url: str = "",
        bot_agents: tuple[str, ...] = (),
        bot_owner: str = "",
        feedback: Callable[[str, bool], object] | None = None,
    ) -> None:
        self.agents = {agent.name: agent for agent in agents}
        self.db = db
        # 안 주면 메모리에 둔다. 그러면 서버를 껐다 켠 뒤에는 이어 갈 수 없다
        self.checkpointer = checkpointer or InMemorySaver()
        self.send = send  # 없으면 알림은 outbox에 쌓이기만 한다
        # ("dog:<실행 번호>", 승인했는지). 사람의 결정을 LLM 기록에 표시한다
        self.feedback = feedback
        self.approval_base_url = approval_base_url
        self.bot_agents = bot_agents  # 봇 글로브를 고르는 기준. 비면 봇을 안 쓴다
        self.bot_owner = bot_owner  # 봇이 맡는 글로브의 주인

    def submit(self, installation_id: UUID, payload: dict) -> str:
        """사용자 입력을 접수하고 접수 ID를 돌려준다."""
        agent, ctx = self._load(installation_id)
        # 넘기기는 사용자가 보낸 입력을 처리할 때만 연다. 보내는 곳은 서버가 정한다
        ctx = replace(ctx, handoff=partial(self._handoff, installation_id))
        with self._as_globe(ctx):
            accepted_id = agent.accept(ctx, payload)
        if agent.run_on_accept:
            try:
                self.run_pending(installation_id)
            except Exception as error:  # 접수는 됐다. 스케줄이 다시 집는다
                log.error(
                    "접수한 일 실행 실패: %s (%s)", agent.name, type(error).__name__
                )
        return accepted_id

    def existing(self, installation_id: UUID, payload: dict) -> dict | None:
        """같은 것을 이미 받았으면 그 기록. 알려 주지 않는 에이전트면 None.

        접수하기 전에 불러야 이번에 만든 실행과 섞이지 않는다.
        """
        agent, ctx = self._load(installation_id)
        find = getattr(agent, "existing", None)
        if find is None:
            return None
        with self._as_globe(ctx):
            return find(ctx, payload)

    def configure(
        self, installation_id: UUID, config: dict, enabled: bool | None = None
    ) -> None:
        """보낸 설정만 바꾸고 나머지는 그대로 둔다. 끄면 승인 대기는 정리 작업이 만료시킨다."""
        with self.db() as session:
            row = store.get_installation(session, installation_id, lock=True)
            if row is None or row.agent not in self.agents:
                raise InvalidInput("설치되지 않은 에이전트입니다")
            # 켤 때도 검사한다. 꼭 필요한 설정이 빠진 채로 켜지 않는다
            if config or enabled:
                checked = _settings(self.agents[row.agent], row.config, config)
                if config:
                    row.config = checked
            if enabled is not None:
                if enabled and not row.enabled:
                    row.reenabled_at = datetime.now(SEOUL)
                row.enabled = enabled
            session.flush()

    def install(self, workspace_id: UUID, name: str, config: dict) -> None:
        """글로브에 에이전트를 설치한다. 이미 있으면 아무것도 바꾸지 않는다."""
        agent = self.agents.get(name)
        if agent is None:
            raise InvalidInput("등록되지 않은 에이전트입니다")
        with self.db() as session:
            if store.find_installation(session, workspace_id, name):
                return
            # 설정이 모자라면 여기서 멈춰 설치되지 않는다
            settings = _settings(agent, {}, config)
            store.add_installation(session, workspace_id, name, settings)

    def erase(self, installation_id: UUID) -> None:
        """이 설치가 모은 자료를 지운다. 꺼 둔 요정도 된다.

        실행 기록, 승인, 감사로그와 밖에 만든 일정·할 일은 남는다.
        """
        agent, ctx = self._load(installation_id, enabled_only=False)
        erase = getattr(agent, "erase", None)
        if erase is None:
            raise InvalidInput("지울 자료가 없는 요정이에요")
        with self.db() as session:
            # 설치를 잠그는 동안에는 새 실행과 새 자료가 들어오지 못한다
            store.get_installation(session, installation_id, lock=True)
            if store.has_unfinished_run(session, installation_id):
                raise Busy(
                    "처리 중이거나 답을 기다리는 일이 있어요. 끝낸 뒤에 지워 주세요"
                )
            with self._as_globe(ctx):
                erase(ctx)
            store.blank_bot_prompts(session, installation_id)
            # MANUAL_REQUIRED도 지운다. 사람이 복구할 ID는 runs.external_ids와 audit에 남는다
            finished = [status for status in S if is_final(status)]
            found = store.find_old_checkpoints(session, finished, None, installation_id)
        self._delete_checkpoints(found)

    def saved_in_app(self, run_id: UUID) -> bool:
        """일정을 구글이 아니라 앱에 넣은 실행인지."""
        with self.db() as session:
            run = store.get_run(session, run_id)
            if run is None or not any(
                key.startswith("calendar.") for key in run.external_ids
            ):
                return False
            installation = store.get_installation(session, run.installation_id)
        if installation is None:
            return False
        with in_globe(self.db, installation.workspace_id):
            return not_linked("google_calendar")

    def view(self, installation_id: UUID, query: dict[str, str]) -> dict:
        """에이전트가 열어 주는 읽기 전용 화면. 꺼진 설치도 볼 수 있다."""
        with self.db() as session:
            row = store.get_installation(session, installation_id)
        name = row.agent if row else ""
        show = getattr(self.agents.get(name), "view", None)
        if show is None:
            raise NoView
        _, ctx = self._load(installation_id, enabled_only=False)
        try:
            with self._as_globe(ctx):
                found = show(ctx, query)
            if not isinstance(found, dict):
                raise TypeError
            sent = json.dumps(found, ensure_ascii=False, allow_nan=False)
            return json.loads(sent.encode())  # 보낼 수 없는 글자가 있으면 여기서 멈춘다
        except InvalidInput:
            raise
        except Exception as error:
            # 오류 문구에는 화면 내용이 섞일 수 있어 종류만 남긴다
            log.error("화면 읽기 실패: %s (%s)", name, type(error).__name__)
            raise ViewUnavailable from None

    def _handoff_targets(self, installation_id: UUID) -> list[HandoffTarget]:
        with self.db() as session:
            rows = store.find_handoff_targets(session, installation_id)
        return [HandoffTarget(str(globe), name) for globe, name, _ in rows]

    def _handoff(self, source: UUID, globe_id: str, payload: dict) -> Handoff:
        """같은 주인의 다른 글로브에 접수한다. 오류에는 글 내용을 담지 않는다."""
        try:  # 여기까지의 실패는 확실히 접수 전이다
            with self.db() as session:  # 에이전트가 준 번호는 지금 다시 확인한다
                rows = store.find_handoff_targets(session, source)
            targets = {str(globe): installation for globe, _, installation in rows}
            target = targets[str(globe_id)]
            agent, ctx = self._load(target)
        except Exception as error:
            log.warning("넘기지 않음 (%s)", type(error).__name__)
            raise HandoffRefused("넘길 수 없는 곳이에요") from None
        try:
            # 이 ctx에는 handoff가 없어 두 글로브가 한 번에 주고받지 못한다
            with self._as_globe(ctx):
                accepted_id = agent.accept(ctx, dict(payload))
        except InvalidInput:
            raise HandoffRefused("받는 곳에서 접수하지 않았어요") from None
        except Exception as error:
            log.error("넘긴 접수 실패: %s (%s)", agent.name, type(error).__name__)
            raise HandoffUnknown from None
        failed: list = []
        if agent.run_on_accept:
            try:
                self.run_pending(target, failed)
            except Exception as error:  # 접수는 됐다
                log.error("넘긴 실행 실패: %s (%s)", agent.name, type(error).__name__)
                failed.append(target)
        return Handoff(accepted_id, run_failed=bool(failed))

    def records(
        self, workspace_id: UUID, only: str | None = None
    ) -> tuple[list[dict], list[str]]:
        """(최신순 기록 카드, 읽지 못한 에이전트 이름). 꺼진 설치의 기록도 읽는다."""
        with self.db() as session:
            rows = store.list_installations(session, workspace_id)
        found: list[dict] = []
        failed: list[str] = []
        for row in rows:
            ask = getattr(self.agents.get(row.agent), "records", None)
            if ask is None or only not in (None, row.agent):
                continue
            try:
                _, ctx = self._load(row.id, enabled_only=False)
                with self._as_globe(ctx):
                    checked = _check_records(list(islice(ask(ctx), MAX_RECORDS)))
            except Exception as error:
                # 오류 문구에는 카드 내용이 섞일 수 있어 종류만 남긴다
                log.error("기록 읽기 실패: %s (%s)", row.agent, type(error).__name__)
                failed.append(row.agent)
                continue
            found += [{"agent": row.agent, **asdict(record)} for record in checked]
        found.sort(key=lambda record: record["at"], reverse=True)
        return found, failed

    def questions(self, installation_id: UUID) -> list[Question]:
        """답을 기다리는 질문. 질문하지 않는 에이전트면 비어 있다."""
        agent, ctx = self._load(installation_id)
        with self._as_globe(ctx):
            return agent.questions(ctx) if isinstance(agent, Asks) else []

    def home(self, workspace_id: UUID) -> dict:
        """글로브의 할 일과 최근 기록. 원문과 카드 내용은 넣지 않는다.

        한 요정이 실패해도 나머지는 담고, 실패한 요정 이름은 unavailable에 적는다.
        """
        with self.db() as session:
            rows = store.list_installations(session, workspace_id)
            approvals = store.list_runs(session, workspace_id, S.WAITING_APPROVAL)
            failed_runs = store.list_unresolved_runs(session, workspace_id)
            # 기록 카드가 없는 요정은 실행 목록으로 보여 준다. 무엇을 했는지는 모른다
            recent = [
                {
                    "agent": run["agent"],
                    "at": run["created_at"],
                    "what": None,
                    "result": run["status"],
                }
                for row in rows
                if not hasattr(self.agents.get(row.agent), "records")
                for run in store.list_runs(session, workspace_id, agent=row.agent)
            ]
        records, unavailable = self.records(workspace_id)
        recent += [
            {
                "agent": r["agent"],
                "at": r["at"],
                "what": r["title"],
                "result": r["status"],
            }
            for r in records
        ]
        recent.sort(key=lambda one: one["at"], reverse=True)

        questions = []
        for row in rows:
            if not row.enabled or row.agent not in self.agents:
                continue
            try:
                questions += [
                    {"agent": row.agent, "id": q.id, "title": q.title}
                    for q in self.questions(row.id)
                ]
            except Exception as error:  # 질문 내용이 섞일 수 있어 종류만 남긴다
                log.error("질문 읽기 실패: %s (%s)", row.agent, type(error).__name__)
                unavailable.append(row.agent)
        return {
            "todo": {
                "approvals": approvals,
                "questions": questions,
                "failed": failed_runs,
            },
            "recent": recent[:10],
            "unavailable": sorted(set(unavailable)),
        }

    def overview(self, installation_id: UUID) -> list[str]:
        agent, ctx = self._load(installation_id)
        with self._as_globe(ctx):
            return agent.overview(ctx) if isinstance(agent, Asks) else []

    def run_pending(
        self,
        installation_id: UUID,
        failed: list | None = None,
        *,
        scheduled: bool = False,
    ) -> list[UUID]:
        """처리할 대상을 모아 하나씩 실행한다. 이미 처리한 일은 다시 하지 않는다.

        failed를 주면 이번에 실패한 것을 거기에 담는다.
        """
        agent, ctx = self._load(installation_id)
        started: list[UUID] = []
        collect = (
            getattr(agent, "collect_scheduled", agent.collect)
            if scheduled
            else agent.collect
        )
        with self._as_globe(ctx):
            for item in collect(ctx):
                try:
                    started.append(self._start(agent, ctx, item, failed))
                except Exception as error:
                    if failed is not None:
                        failed.append(item)
                    log.error(
                        "실행 시작 실패: %s (%s)", agent.name, type(error).__name__
                    )
        return started

    def run_requested(self, installation_id: UUID) -> tuple[S, bool]:
        """사용자 요청으로 한 건을 실행한다. 이미 있으면 그 상태를 돌려준다."""
        agent, ctx = self._load(installation_id)
        collect = getattr(agent, "collect_requested", None)
        if collect is None:
            raise InvalidInput("바로 요청할 수 없는 에이전트예요")
        item = collect(ctx)
        with self.db() as session:
            if store.waiting_runs(session, installation_id):
                return S.WAITING_APPROVAL, True
            latest = store.find_latest_run(
                session, installation_id, agent.business_key(item)
            )
            if latest is not None:
                # 정기 실행에서 건너뛴 날에도 한 번은 수동으로 요청할 수 있다.
                first_skip = latest.status == S.SKIPPED and latest.attempt == 1
                # FAILED는 외부에 남은 것이 없다. 같은 날 다시 요청할 수 있다
                if latest.status != S.FAILED and not first_skip:
                    return S(latest.status), True
                item = {**item, "attempt": latest.attempt + 1}
        run_id = self._start(agent, ctx, item)
        with self.db() as session:
            run = store.get_run(session, run_id)
            if run is None:
                raise InvalidInput("운동 제안 실행을 찾지 못했어요")
            return S(run.status), False

    def with_card_text(self, workspace_id: UUID, runs: list[dict]) -> list[dict]:
        """실행마다 승인 카드의 제목(title)과 설명(summary)을 붙인다. 주인에게만 보낸다.

        저장해 둔 중간 상태에서 카드를 다시 만든다. 카드까지 가지 않았거나 중간
        상태를 지운 실행(끝나고 7일)은 None이다.
        shortcut: 실행마다 중간 상태를 읽는다. 목록이 느리면 runs에 제목 칸을 둔다.
        """
        with self.db() as session:
            rows = store.list_installations(session, workspace_id)
        installations = {row.agent: row.id for row in rows}
        shown = []
        for run in runs:
            title = summary = None
            try:
                agent, ctx = self._load(installations[run["agent"]], enabled_only=False)
                with self._as_globe(ctx):
                    graph, config = self._graph(agent, ctx, run["run_id"])
                    card = agent.approval_card(graph.get_state(config).values)
                title, summary = card.title, card.summary
            except Exception as error:  # 문구에는 카드 내용이 섞일 수 있다
                log.debug("카드 없음: %s (%s)", run["agent"], type(error).__name__)
            shown.append({**run, "title": title, "summary": summary})
        return shown

    def card(self, run_id: UUID) -> dict:
        """승인을 기다리는 실행의 승인 카드."""
        run = self._waiting_run(run_id)
        agent, ctx = self._load(run.installation_id)
        with self._as_globe(ctx):
            card = self._waiting_card(run_id, *self._graph(agent, ctx, run_id))
            if not_linked("discord"):  # 건너뛸 일은 한다고 적지 않는다
                planned = [x for x in card["planned"] if not _DISCORD_LINE.match(x)]
                card = {**card, "planned": planned}
            # 할 일 제목은 직접 하도록 그대로 보여 주고, 만들지 않는다고만 알린다
            if any(x.startswith("할 일:") for x in card["planned"]) and not_linked(
                "todoist"
            ):
                note = "Todoist 연결이 없어 할 일은 앱에 저장해요"
                card = {**card, "summary": [*card["summary"], note]}
            if any(_CALENDAR_LINE.match(x) for x in card["planned"]) and not_linked(
                "google_calendar"
            ):
                planned = [_CALENDAR_LINE.sub("앱 달력", x) for x in card["planned"]]
                summary = [*card["summary"], "캘린더 연결이 없어 앱에 저장해요"]
                card = {**card, "planned": planned, "summary": summary}
        return card

    def decide(
        self,
        run_id: UUID,
        approved: bool,
        by: str,
        choice: str | None = None,
        reason: str | None = None,
    ) -> RunStatus:
        """승인하거나 거절한다. 승인하면 멈춘 곳부터 이어서 실행한다."""
        run = self._waiting_run(run_id)
        if approved:  # 거절은 에이전트가 꺼져 있어도 할 수 있다
            agent, ctx = self._load(run.installation_id)
            journal = _Journal()
            with self._as_globe(ctx):
                graph, config = self._graph(agent, ctx, run_id, journal)
                card = self._waiting_card(run_id, graph, config)
            if choice not in (card["choices"] or [None]):
                raise InvalidInput("고를 수 없는 값입니다")

        with self.db() as session:
            decision = store.save_decision(
                session,
                run_id,
                "approved" if approved else "rejected",
                by,
                choice,
                reason,
            )
            if decision is None:
                raise AlreadyDecided
            new = {
                "approved": S.EXECUTING,
                "rejected": S.REJECTED,
                "expired": S.EXPIRED,
            }[decision]
            actor = "core" if decision == "expired" else by
            store.set_status(session, run_id, S.WAITING_APPROVAL, new, actor=actor)

        if new != S.EXPIRED:  # 만료는 사람의 판단이 아니다
            self._mark(run, approved)

        if decision == "approved":  # 거절과 만료는 안 오른다
            self._earn(run.installation_id, "answer", f"answer:{run_id}")
        if new != S.EXECUTING:
            return new  # 그래프를 이어서 돌리지 않으므로 외부는 바뀌지 않는다
        with self._as_globe(ctx):
            return self._resume(agent, graph, config, run_id, choice, journal)

    def _mark(self, run: Run, approved: bool) -> None:
        if self.feedback is None:
            return
        try:
            with self.db() as session:
                row = store.get_installation(session, run.installation_id)
            if row is not None:
                self.feedback(f"{row.agent}:{run.id}", approved)
        except Exception as error:  # 결정은 이미 저장했다
            log.warning("결정 표시 실패 (%s)", type(error).__name__)

    def affinity_rule(self, installation: AgentInstallation) -> AgentConfig:
        """이 설치의 친밀도 설정. 설치 설정 > 요정이 따로 정한 값 > 관리자 기본값 순이다.

        저장한 설정이 틀리면 뒤의 것으로 넘어간다.
        """
        model = getattr(
            self.agents.get(installation.agent), "config_model", AgentConfig
        )
        with self.db() as session:
            chosen = settings.value(session, settings.AFFINITY, {})
        base = AgentConfig.model_fields
        shared = {
            name: value
            for name, value in chosen.items()
            if name in base
            and getattr(model, "model_fields", base)[name].default == base[name].default
        }
        own = installation.config
        for values in ({**shared, **own}, own, shared, {}):
            try:
                loaded = model(**values)
            except Exception as error:
                log.warning("설정을 읽지 못함 (%s)", type(error).__name__)
                continue
            if isinstance(loaded, AgentConfig):
                return loaded
        return AgentConfig()

    def _earn(self, installation_id: UUID, reason: str, key: str) -> None:
        try:
            with self.db() as session:
                row = store.get_installation(session, installation_id)
                assert row is not None  # 접수하거나 실행 중인 설치다
                points = self.affinity_rule(row).affinity_points
                store.add_affinity(session, installation_id, reason, key, points)
        except Exception as error:  # 점수 때문에 하던 일이 실패하면 안 된다
            log.error("친밀도를 올리지 못했습니다 (%s)", type(error).__name__)

    def affinity(self, installation: AgentInstallation) -> dict:
        """지금 점수, 마지막 활동 시각, 함께한 횟수(간식 뺀 기록 수)."""
        with self.db() as session:
            events = store.list_affinity(session, installation.id)
            together = store.count_together(session, installation.id)
        rule = self.affinity_rule(installation)
        decay = (
            (rule.affinity_first_day, rule.affinity_first_loss),
            (rule.affinity_second_day, rule.affinity_second_loss),
        )
        return {
            "score": score(events, datetime.now(SEOUL), decay),
            "last_active_at": events[-1][0] if events else None,
            "together": together,
        }

    def retry(self, run_id: UUID) -> UUID:
        """끝난 실행의 일을 다음 attempt로 다시 실행한다. 승인도 새로 받는다.

        뒤에 만든 실행이 이미 있으면 새로 만들지 않고 가장 최근 것의 ID를 돌려준다.
        """
        with self.db() as session:
            run = store.get_run(session, run_id)
        if run is None:
            raise InvalidInput("없는 실행입니다")
        if run.status not in RETRYABLE:
            raise NotRetryable
        agent, ctx = self._load(run.installation_id)
        with self.db() as session:
            latest = store.find_latest_run(
                session, run.installation_id, run.business_key
            )
        if latest and latest.id != run_id:
            return latest.id
        with self._as_globe(ctx):
            # collect가 돌려준 일을 다시 한다(탐지견의 새 방문 시각도 여기로 온다).
            # 없으면 에이전트가 허락한 때에만 멈춘 지점의 지난번 대상을 쓴다.
            # 끝난 일을 스스로 닫는 에이전트를 옛 대상으로 돌리면 닫은 일이 되살아난다
            item = next(
                (
                    found
                    for found in agent.collect(ctx)
                    if agent.business_key(found) == run.business_key
                ),
                None,
            )
            if item is None and getattr(agent, "retry_saved_item", False):
                graph, config = self._graph(agent, ctx, run_id)
                item = graph.get_state(config).values.get("item")
            if item is None:
                raise RetryUnavailable
            # 동시에 두 번 눌러도 attempt가 같아 실행은 하나만 생긴다
            return self._start(agent, ctx, {**item, "attempt": run.attempt + 1})

    def run_scheduled(self, name: str) -> None:
        """에이전트의 켜진 설치를 모두 실행한다. 하나가 실패해도 나머지는 계속한다.

        꺼진 설치는 실행하지 않고, 에이전트에 cleanup이 있으면 그것만 부른다.
        """
        with self.db() as session:
            installations = store.find_enabled_installations(session, name)
        for installation_id in installations:
            try:
                self.run_pending(installation_id, scheduled=True)
            except Exception as error:
                log.error("정기 실행 실패: %s (%s)", name, type(error).__name__)
        cleanup = getattr(self.agents.get(name), "cleanup", None)
        if cleanup is None:
            return
        with self.db() as session:
            off = store.find_enabled_installations(session, name, enabled=False)
        for installation_id in off:
            try:
                _, ctx = self._load(installation_id, enabled_only=False)
                with self._as_globe(ctx):
                    cleanup(ctx)
            except Exception as error:
                log.error("정기 정리 실패: %s (%s)", name, type(error).__name__)

    def send_notifications(self, now: datetime | None = None) -> None:
        """쌓인 알림을 보낸다."""
        if self.send:
            outbox.send_pending(
                self.db,
                self.agents,
                self.send,
                self.approval_base_url,
                now,
                self.bot_agents,
                self.bot_owner,
            )

    def expire_approvals(self) -> list[UUID]:
        """24시간이 지난 승인 대기를 끝낸다. 바꾼 실행의 ID를 돌려준다."""
        with self.db() as session:
            found = store.find_expired_approvals(session)
        expired = []
        for run_id in found:
            try:
                with self.db() as session:
                    store.set_lock_timeout(session, LOCK_TIMEOUT)
                    # 그 사이 누가 결정했으면 None이다. 결정 저장에 성공한 쪽만 상태를 바꾼다
                    if (
                        store.save_decision(
                            session, run_id, "expired", "core", None, None
                        )
                        is None
                    ):
                        continue
                    store.set_status(session, run_id, S.WAITING_APPROVAL, S.EXPIRED)
                expired.append(run_id)
            except Exception as error:
                log.error("승인 만료 처리 실패: %s (%s)", run_id, type(error).__name__)
        return expired

    def close_stale(self) -> list[UUID]:
        """도중에 꺼져 멈춘 실행을 끝낸다. 이어서 실행하지는 않는다. 바꾼 실행의 ID를 돌려준다."""
        to = {
            S.RECEIVED: S.FAILED,
            S.VALIDATED: S.FAILED,
            S.PLANNED: S.FAILED,
            S.EXECUTING: S.MANUAL_REQUIRED,  # 만든 것이 있을 수 있다
            S.COMPENSATING: S.MANUAL_REQUIRED,
        }
        with self.db() as session:
            found = store.find_idle_runs(session, list(to), STALE)
        closed = []
        for run_id, now in found:
            try:
                with self.db() as session:
                    store.set_lock_timeout(session, LOCK_TIMEOUT)
                    # 그 사이 다른 서버가 손댔으면 바꾸지 않는다
                    store.set_status(
                        session,
                        run_id,
                        S(now),
                        to[S(now)],
                        error="Interrupted",
                        idle=STALE,
                    )
            except InvalidTransition:
                continue
            except Exception as error:
                log.error("멈춘 실행 정리 실패: %s (%s)", run_id, type(error).__name__)
                continue
            closed.append(run_id)
        return closed

    def purge_checkpoints(self) -> list[UUID]:
        """끝난 지 오래된 실행의 멈춘 지점을 지운다. 실행 기록과 감사로그는 남는다.

        오래된 방문 기록도 여기서 함께 지운다.
        """
        with self.db() as session:
            store.delete_old_visits(session)
            found = store.find_old_checkpoints(session, _PURGEABLE, CHECKPOINT_TTL)
        return self._delete_checkpoints(found)

    def _forget(self, installation_id: UUID, business_key: str) -> None:
        """이 일의 끝난 실행은 기다리지 않고 지운다. 못 지운 것은 7일 뒤 다시 한다."""
        try:
            with self.db() as session:
                found = store.find_old_checkpoints(
                    session, _PURGEABLE, None, installation_id, business_key
                )
        except Exception as error:  # 부른 쪽의 일은 이미 끝났다
            log.error("멈춘 지점 조회 실패 (%s)", type(error).__name__)
            return
        self._delete_checkpoints(found)

    def _delete_checkpoints(self, found: list[tuple[UUID, str]]) -> list[UUID]:
        purged = []
        for run_id, agent in found:
            try:
                self.checkpointer.delete_thread(f"{agent}:{run_id}")
                with self.db() as session:
                    store.record_tool(session, run_id, {}, "checkpoint_deleted")
            except Exception as error:
                log.error("멈춘 지점 삭제 실패: %s (%s)", run_id, type(error).__name__)
                continue
            purged.append(run_id)
        return purged

    def _waiting_run(self, run_id: UUID) -> Run:
        with self.db() as session:
            run = store.get_run(session, run_id)
        if run is None:
            raise InvalidInput("없는 실행입니다")
        if run.status != S.WAITING_APPROVAL:
            raise AlreadyDecided
        return run

    def _waiting_card(self, run_id: UUID, graph, config: dict) -> dict:
        waiting = graph.get_state(config).interrupts
        if not waiting:
            self._waiting_run(run_id)  # 그 사이 다른 요청이 결정했으면 AlreadyDecided
            raise ResumeUnavailable
        return waiting[0].value

    def _load(
        self, installation_id: UUID, enabled_only: bool = True
    ) -> tuple[Agent, PlatformContext]:
        with self.db() as session:
            row = store.get_installation(session, installation_id)
        if (
            row is None
            or row.agent not in self.agents
            or (enabled_only and not row.enabled)
        ):
            raise InvalidInput("설치되지 않았거나 꺼진 에이전트입니다")
        agent = self.agents[row.agent]
        ctx = PlatformContext(
            workspace_id=str(row.workspace_id),
            installation_id=str(installation_id),
            config=check_config(agent, row.config),
            send=lambda name, payload: self._send(row.workspace_id, name, payload),
            handoff_targets=partial(self._handoff_targets, installation_id),
            forget=partial(self._forget, installation_id),
            earn=partial(self._earn, installation_id),
        )
        return agent, ctx

    def _send(self, workspace_id: UUID, name: str, payload: dict) -> str:
        """다른 에이전트에 접수만 한다. 여기서 실행까지 하면 그래프 안에서 그래프가 돈다."""
        with self.db() as session:
            row = store.find_installation(session, workspace_id, name)
        if row is None:
            raise RejectedError("맡길 에이전트가 이 글로브에 없습니다")
        try:
            agent, ctx = self._load(row.id)
            with self._as_globe(ctx):
                return agent.accept(ctx, payload)
        except InvalidInput as error:  # 접수하지 않은 것이 분명하다
            raise RejectedError(str(error)) from None

    def _as_globe(self, ctx: PlatformContext) -> AbstractContextManager[None]:
        """에이전트를 부르는 곳은 모두 이 안이어야 주인의 .env가 남에게 열리지 않는다."""
        return in_globe(self.db, UUID(ctx.workspace_id))

    def _graph(
        self,
        agent: Agent,
        ctx: PlatformContext,
        run_id: UUID,
        journal: _Journal | None = None,
    ):
        journal = journal or _Journal()
        run_ctx = replace(
            ctx,
            request_approval=_request_approval,
            execute=lambda steps: self._execute(agent, ctx, run_id, steps, journal),
        )
        graph = agent.build_graph(run_ctx).compile(checkpointer=self.checkpointer)
        return graph, {"configurable": {"thread_id": f"{agent.name}:{run_id}"}}

    def _start(
        self,
        agent: Agent,
        ctx: PlatformContext,
        item: dict,
        failed: list | None = None,
    ) -> UUID:
        with self.db() as session:
            run_id, created = store.create_run(
                session,
                UUID(ctx.installation_id),
                agent.business_key(item),
                item.get("attempt", 1),
            )
            if not created:
                return run_id
            store.set_status(session, run_id, S.RECEIVED, S.VALIDATED)

        token = current_run.set(f"{agent.name}:{run_id}")
        graph = config = None
        try:
            graph, config = self._graph(agent, ctx, run_id)
            with self._record_lookups(run_id):
                state = graph.invoke({"item": item}, config)
        except Exception as error:
            # 승인 전이라 외부에 쓴 것이 없다
            node = _stopped_node(graph, config)
            self._finish(run_id, S.VALIDATED, S.FAILED, error, node)
            if failed is not None:
                failed.append(run_id)
            return run_id
        finally:
            current_run.reset(token)

        # 트랜잭션 밖에서 꺼낸다. 못 꺼내도 승인 대기는 열어야 한다
        node = _stopped_node(graph, config) if "__interrupt__" in state else None
        try:
            with self.db() as session:
                if "__interrupt__" in state:
                    store.set_status(session, run_id, S.VALIDATED, S.PLANNED)
                    store.set_status(
                        session,
                        run_id,
                        S.PLANNED,
                        S.WAITING_APPROVAL,
                        node=node,  # 승인을 요청한 노드
                    )
                    store.open_approval(session, run_id)
                else:
                    reason = state.get("skip_reason")
                    store.set_status(
                        session,
                        run_id,
                        S.VALIDATED,
                        S.SKIPPED,
                        # 다른 알림처럼 보이지 않게 한 줄로 줄인다
                        skip_reason=" ".join(
                            str(reason or "").replace("\0", " ").split()
                        )[:200],
                    )
        except InvalidTransition:  # 너무 오래 걸려 그 사이 close_stale이 끝냈다
            log.error("이미 끝난 실행입니다")
        return run_id

    @contextmanager
    def _record_lookups(self, run_id: UUID):
        """이 안의 조회를 모아 audit에 남긴다. 실패해도 남기고, 원래 오류는 그대로다."""
        with collect_calls() as box:
            try:
                yield
            finally:
                for detail in summaries(box):
                    try:  # 기록에 실패해도 실행 결과는 그대로다
                        with self.db() as session:
                            store.record_tool(session, run_id, detail, "lookup")
                    except Exception as failed:
                        log.error("조회 기록 실패 (%s)", type(failed).__name__)

    def _resume(
        self,
        agent: Agent,
        graph,
        config: dict,
        run_id: UUID,
        choice: str | None,
        journal: _Journal,
    ) -> RunStatus:
        token = current_run.set(f"{agent.name}:{run_id}")
        try:
            try:
                with self._record_lookups(run_id):
                    state = graph.invoke(Command(resume={"choice": choice}), config)
                if "__interrupt__" in state:
                    raise RuntimeError("승인은 한 번만 요청할 수 있습니다")
            except Exception as error:
                node = _stopped_node(graph, config)
                return self._fail(run_id, journal, error, node)
            return self._finish(run_id, S.EXECUTING, S.SUCCEEDED)
        finally:
            current_run.reset(token)

    def _fail(
        self,
        run_id: UUID,
        journal: _Journal,
        error: Exception,
        node: str | None = None,
    ) -> RunStatus:
        """실패한 실행을 FAILED, 되돌리기, MANUAL_REQUIRED 중 하나로 보낸다."""
        with self.db() as session:
            run = store.get_run(session, run_id)
        stored = set(run.external_ids) if run else set()
        # 저장하지 못한 ID가 있으면 사람이 찾을 수 있게 다시 저장해 본다
        try:
            with self.db() as session:
                for key, (_, external_id) in journal.made.items():
                    store.save_external_id(session, run_id, key, external_id)
        except Exception as failed:
            log.error("만든 ID 저장 실패 (%s)", type(failed).__name__)

        # 적혀 있는데 지울 방법을 모르는 것이 있으면 되돌렸다고 할 수 없다
        known = run is not None and not journal.unsure and stored <= set(journal.made)
        if known and not journal.made:
            if error is journal.clean or isinstance(error, RejectedError):
                return self._finish(run_id, S.EXECUTING, S.FAILED, error, node)
        elif known and error is journal.clean:
            return self._compensate(run_id, journal, error, node)
        return self._finish(run_id, S.EXECUTING, S.MANUAL_REQUIRED, error, node)

    def _compensate(
        self,
        run_id: UUID,
        journal: _Journal,
        error: Exception,
        node: str | None = None,
    ) -> RunStatus:
        """만든 것을 거꾸로 지운다. 전부 없어진 것을 확인해야 COMPENSATED다."""
        status = self._finish(run_id, S.EXECUTING, S.COMPENSATING, error, node)
        if status != S.COMPENSATING:  # 다른 곳에서 먼저 끝냈다
            return status

        left = False
        for key, (action, external_id) in reversed(list(journal.made.items())):
            if external_id == SKIPPED:
                continue
            item = key.split(":", 1)[1]
            call = partial(self._call, run_id, action.name, item)
            try:
                with self.db() as session:
                    run = store.get_run(session, run_id)
            except Exception as failed:  # 확인하지 못해도 나머지는 지운다
                log.error("상태 확인 실패 (%s)", type(failed).__name__)
            else:
                # 그 사이 close_stale이 사람에게 넘겼으면 더 지우지 않는다
                if run is not None and run.status != S.COMPENSATING:
                    return S(run.status)
            failure = None
            try:
                call("undo", partial(action.undo, external_id), external_id)
            except Exception as failed:
                failure = type(failed).__name__
            try:
                verify = partial(action.verify, external_id)
                gone = not call("verify_undo", verify, external_id)
            except Exception as failed:
                gone, failure = False, failure or type(failed).__name__
            left = left or not gone
            if not gone:
                log.error("되돌리기 실패: %s (%s)", action.name, failure)
            detail = {
                "action": action.name,
                "external_id": external_id,
                "undone": gone,
                "error": failure,
            }
            try:
                with self.db() as session:
                    store.record_undo(session, run_id, detail)
            except Exception as failed:  # 기록에 실패해도 나머지는 지운다
                log.error("되돌리기 기록 실패 (%s)", type(failed).__name__)

        new = S.MANUAL_REQUIRED if left else S.COMPENSATED
        return self._finish(run_id, S.COMPENSATING, new, node=node)

    def _finish(
        self,
        run_id: UUID,
        now: RunStatus,
        new: RunStatus,
        error: Exception | None = None,
        node: str | None = None,
    ) -> RunStatus:
        """상태를 바꾼다. 그 사이 다른 곳에서 바꿨으면 지금 상태를 돌려준다."""
        # 오류 메시지에는 사용자가 쓴 글이 섞일 수 있어 종류만 남긴다
        name = type(error).__name__ if error else None
        if name:
            log.error("실행 실패: %s -> %s (%s)", now, new, name)
        try:
            with self.db() as session:
                store.set_status(session, run_id, now, new, error=name, node=node)
        except InvalidTransition:
            with self.db() as session:
                run = store.get_run(session, run_id)
            if run is None:
                raise
            log.error("이미 다른 곳에서 바꾼 실행입니다: %s", run.status)
            return S(run.status)
        return new

    def _must_be_executing(self, run_id: UUID) -> None:
        with self.db() as session:
            run = store.get_run(session, run_id)
        if run is None or run.status != S.EXECUTING:
            raise PermissionError("승인되지 않았거나 이미 끝난 실행입니다")

    def _call[T](
        self,
        run_id: UUID,
        action: str,
        item: str,
        stage: str,
        call: Callable[[], T],
        external_id: str | None = None,
    ) -> T:
        """외부 도구를 한 번 부르고 audit에 남긴다. 입력값과 오류 문구는 넣지 않는다."""
        started = time.monotonic()
        result, error = "error", None
        retries = [0, 0]
        try:
            with count_retries() as retries, without_lookups():
                value = call()
            if stage == "find_existing":
                result, external_id = (
                    "found" if value else "none",
                    cast(str | None, value),
                )
            elif stage.startswith("verify"):
                result = "present" if value else "absent"
            else:
                result = "ok"
                if stage == "do":
                    external_id = cast(str, value)
            return value
        except Exception as failed:
            error = type(failed).__name__
            raise
        finally:
            detail = {
                "action": action,
                "item": item,
                "stage": stage,
                "result": result,
                "ms": round((time.monotonic() - started) * 1000),
                "external_id": external_id,
                "error": error,
                "retries": retries[0],
                "read_retries": retries[1],
                "node": current_node(),
            }
            try:  # 기록에 실패해도 실행 결과는 그대로다
                with self.db() as session:
                    store.record_tool(session, run_id, detail)
            except Exception as failed:
                log.error("도구 호출 기록 실패 (%s)", type(failed).__name__)

    def _execute(
        self,
        agent: Agent,
        ctx: PlatformContext,
        run_id: UUID,
        steps: list[Step],
        journal: _Journal,
    ) -> dict[str, str]:
        with _before_write(journal):
            self._must_be_executing(run_id)

            # 쓰기 전에 전부 확인한다. 허용되지 않은 Action이면 여기서 KeyError로 멈춘다
            actions = agent.actions(ctx)
            plan = {
                f"{step.action}:{step.item}": (actions[step.action], step)
                for step in steps
            }
            if len(plan) != len(steps):
                raise ValueError(
                    "같은 Action을 여러 번 하려면 item을 다르게 적어야 합니다"
                )

        made = {}
        for key, (action, step) in plan.items():
            marker = f"{run_id}:{step.item}" if step.item else str(run_id)
            call = partial(self._call, run_id, action.name, step.item)
            with _before_write(journal):
                external_id = call(
                    "find_existing", partial(action.find_existing, marker)
                )
                # 그 사이 close_stale이 사람에게 넘겼으면 더 만들지 않는다
                self._must_be_executing(run_id)
            if not external_id:
                try:
                    external_id = call("do", partial(action.do, step.input, marker))
                except RejectedError as error:  # 분명한 거절은 안 만들어진 것이다
                    journal.clean = error
                    raise
                except Exception:
                    journal.unsure = True
                    raise
            made[key] = external_id
            journal.made[key] = (action, external_id)  # 저장이 실패해도 놓치지 않는다
            with self.db() as session:
                store.save_external_id(session, run_id, key, external_id)

        for key, (action, step) in plan.items():
            if made[key] == SKIPPED:
                continue
            verify = partial(action.verify, made[key])
            if not self._call(
                run_id, action.name, step.item, "verify", verify, made[key]
            ):
                raise ResultUnknownError("만들었는데 다시 조회하니 없습니다")
        return made
