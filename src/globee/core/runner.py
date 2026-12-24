"""실행을 시작하고, 승인을 기다리며 멈추고, 승인되면 이어서 실행한다."""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, replace
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt
from sqlalchemy.orm import Session

from globee.core import store
from globee.core.contract import Agent, ApprovalCard, PlatformContext, Step
from globee.core.db import transaction
from globee.core.errors import InvalidInput, RejectedError, ResultUnknownError
from globee.core.log import current_run
from globee.core.models import Run
from globee.core.states import RunStatus

log = logging.getLogger(__name__)
S = RunStatus


class AlreadyDecided(Exception):
    """이미 승인, 거절, 만료된 실행이다."""


class ResumeUnavailable(Exception):
    """멈춘 지점이 없어 이어 갈 수 없다. 거절은 할 수 있다."""


def _request_approval(card: ApprovalCard) -> str | None:
    return interrupt(asdict(card))["choice"]


class Runner:
    def __init__(
        self,
        agents: list[Agent],
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> None:
        self.agents = {agent.name: agent for agent in agents}
        self.db = db
        # 안 주면 메모리에 둔다. 그러면 서버를 껐다 켠 뒤에는 이어 갈 수 없다
        self.checkpointer = checkpointer or InMemorySaver()

    def submit(self, installation_id: UUID, payload: dict) -> str:
        """사용자 입력을 접수하고 접수 ID를 돌려준다."""
        agent, ctx = self._load(installation_id)
        accepted_id = agent.accept(ctx, payload)
        if agent.run_on_accept:
            self.run_pending(installation_id)
        return accepted_id

    def run_pending(self, installation_id: UUID) -> list[UUID]:
        """처리할 대상을 모아 하나씩 실행한다. 이미 처리한 일은 다시 하지 않는다."""
        agent, ctx = self._load(installation_id)
        return [self._start(agent, ctx, item) for item in agent.collect(ctx)]

    def card(self, run_id: UUID) -> dict:
        """승인을 기다리는 실행의 승인 카드."""
        run = self._waiting_run(run_id)
        agent, ctx = self._load(run.installation_id)
        return self._waiting_card(run_id, *self._graph(agent, ctx, run_id))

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
            graph, config = self._graph(agent, ctx, run_id)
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
            store.set_status(session, run_id, S.WAITING_APPROVAL, new, actor=by)

        if new != S.EXECUTING:
            return new  # 그래프를 이어서 돌리지 않으므로 외부는 바뀌지 않는다
        return self._resume(agent, graph, config, run_id, choice)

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

    def _load(self, installation_id: UUID) -> tuple[Agent, PlatformContext]:
        with self.db() as session:
            row = store.get_installation(session, installation_id)
        if row is None or not row.enabled or row.agent not in self.agents:
            raise InvalidInput("설치되지 않았거나 꺼진 에이전트입니다")
        agent = self.agents[row.agent]
        ctx = PlatformContext(
            workspace_id=str(row.workspace_id),
            installation_id=str(installation_id),
            config=agent.config_model(**row.config),
        )
        return agent, ctx

    def _graph(self, agent: Agent, ctx: PlatformContext, run_id: UUID):
        run_ctx = replace(
            ctx,
            request_approval=_request_approval,
            execute=lambda steps: self._execute(agent, ctx, run_id, steps),
        )
        graph = agent.build_graph(run_ctx).compile(checkpointer=self.checkpointer)
        return graph, {"configurable": {"thread_id": f"{agent.name}:{run_id}"}}

    def _start(self, agent: Agent, ctx: PlatformContext, item: dict) -> UUID:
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
        try:
            graph, config = self._graph(agent, ctx, run_id)
            state = graph.invoke({"item": item}, config)
        except Exception as error:
            # 승인 전이라 외부에 쓴 것이 없다
            self._finish(run_id, S.VALIDATED, S.FAILED, error)
            return run_id
        finally:
            current_run.reset(token)

        with self.db() as session:
            if "__interrupt__" in state:
                store.set_status(session, run_id, S.VALIDATED, S.PLANNED)
                store.set_status(session, run_id, S.PLANNED, S.WAITING_APPROVAL)
                store.open_approval(session, run_id)
            else:
                store.set_status(session, run_id, S.VALIDATED, S.SKIPPED)
        return run_id

    def _resume(
        self, agent: Agent, graph, config: dict, run_id: UUID, choice: str | None
    ) -> RunStatus:
        token = current_run.set(f"{agent.name}:{run_id}")
        try:
            state = graph.invoke(Command(resume={"choice": choice}), config)
            if "__interrupt__" in state:
                raise RuntimeError("승인은 한 번만 요청할 수 있습니다")
        except Exception as error:
            # shortcut: 자동으로 되돌리지 않고 사람에게 넘긴다. 향후에 보상을 붙인다
            with self.db() as session:
                run = store.get_run(session, run_id)
            made = run is None or run.external_ids  # 모르면 만든 것으로 본다
            nothing_made = isinstance(error, RejectedError) and not made
            new = S.FAILED if nothing_made else S.MANUAL_REQUIRED
            return self._finish(run_id, S.EXECUTING, new, error)
        finally:
            current_run.reset(token)
        return self._finish(run_id, S.EXECUTING, S.SUCCEEDED)

    def _finish(
        self,
        run_id: UUID,
        now: RunStatus,
        new: RunStatus,
        error: Exception | None = None,
    ) -> RunStatus:
        # 오류 메시지에는 사용자가 쓴 글이 섞일 수 있어 종류만 남긴다
        name = type(error).__name__ if error else None
        if name:
            log.error("실행 실패: %s -> %s (%s)", now, new, name)
        with self.db() as session:
            store.set_status(session, run_id, now, new, error=name)
        return new

    def _execute(
        self, agent: Agent, ctx: PlatformContext, run_id: UUID, steps: list[Step]
    ) -> dict[str, str]:
        with self.db() as session:
            run = store.get_run(session, run_id)
            if run is None or run.status != S.EXECUTING:
                raise PermissionError("승인되지 않은 실행입니다")

        # 쓰기 전에 전부 확인한다. 허용되지 않은 Action이면 여기서 KeyError로 멈춘다
        actions = agent.actions(ctx)
        plan = {
            f"{step.action}:{step.item}": (actions[step.action], step) for step in steps
        }
        if len(plan) != len(steps):
            raise ValueError("같은 Action을 여러 번 하려면 item을 다르게 적어야 합니다")

        made = {}
        for key, (action, step) in plan.items():
            marker = f"{run_id}:{step.item}" if step.item else str(run_id)
            made[key] = action.find_existing(marker) or action.do(step.input, marker)
            with self.db() as session:
                store.save_external_id(session, run_id, key, made[key])

        for key, (action, _) in plan.items():
            if not action.verify(made[key]):
                raise ResultUnknownError("만들었는데 다시 조회하니 없습니다")
        return made
