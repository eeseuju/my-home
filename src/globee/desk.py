"""창구. 승인 카드, 질문, 결과를 Discord에 올릴 모양으로 만들고 누른 답을 실행에 전달한다.

Discord 라이브러리를 모른다. 그래서 봇 없이도 시험할 수 있다. 화면은 bot.py가 맡는다.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.core import store
from globee.core.contract import Question
from globee.core.db import transaction
from globee.core.errors import InvalidInput
from globee.core.models import AgentInstallation, BotPrompt
from globee.core.runner import AlreadyDecided, ResumeUnavailable, Runner
from globee.core.states import RunStatus, is_final

log = logging.getLogger(__name__)

RESULT = {
    RunStatus.SUCCEEDED: "✅ 끝났어요",
    RunStatus.SKIPPED: "⏭️ 실행할 내용이 없어 건너뛰었어요",
    RunStatus.REJECTED: "🙅 하지 않았어요. 바뀐 것은 없어요",
    RunStatus.EXPIRED: "⌛ 24시간이 지나 닫았어요. 바뀐 것은 없어요",
    RunStatus.FAILED: "❌ 하지 못했어요. 바뀐 것은 없어요",
    RunStatus.COMPENSATED: "↩️ 중간에 실패해서 원래대로 되돌렸어요",
    RunStatus.MANUAL_REQUIRED: "🆘 직접 확인이 필요해요. docs/runbook.md를 봐 주세요",
}


@dataclass
class Prompt:
    """Discord에 올릴 것 하나."""

    id: UUID
    title: str
    lines: list[str]
    buttons: list[dict] = field(default_factory=list)  # {"label", ...답}
    fields: dict[str, str] = field(default_factory=dict)  # 누르면 뜨는 입력 칸
    picks: list[str] = field(default_factory=list)  # 여러 개 고르기


class Desk:
    def __init__(
        self,
        runner: Runner,
        workspace_id: UUID,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        agents: set[str] | None = None,
        follow_up: tuple[str, ...] = ("calendar",),
        post_results: bool = True,
    ) -> None:
        self.runner, self.workspace_id, self.db = runner, workspace_id, db
        self.agents = agents
        self.follow_up = follow_up
        # 웹훅 결과 알림(outbox)과 중복되지 않게 끌 수 있다
        self.post_results = post_results

    def installations(self) -> dict[str, UUID]:
        with self.db() as session:
            rows = session.execute(
                select(AgentInstallation.agent, AgentInstallation.id).where(
                    AgentInstallation.workspace_id == self.workspace_id,
                    AgentInstallation.enabled,
                )
            )
            allowed = self.agents
            return {
                agent: id_
                for agent, id_ in rows
                if agent in self.runner.agents
                and (allowed is None or agent in allowed)
            }

    # ---------- 올릴 것 ----------

    def pending(self) -> list[Prompt]:
        """아직 올리지 않은 것. 올린 뒤 mark_posted를 불러야 다시 나오지 않는다."""
        for installation in self.installations().values():
            try:
                self._gather(installation)
            except Exception as error:  # 한 요정의 고장이 다른 요정을 막지 않게
                log.error("질문을 모으지 못했습니다 (%s)", type(error).__name__)
        with self.db() as session:
            rows = session.scalars(
                select(BotPrompt)
                .join(
                    AgentInstallation, AgentInstallation.id == BotPrompt.installation_id
                )
                .where(
                    AgentInstallation.workspace_id == self.workspace_id,
                    BotPrompt.status == "open",
                    ~BotPrompt.posted,
                )
                .order_by(BotPrompt.created_at)
            )
            return [_prompt(row) for row in rows]

    def mark_posted(self, prompt_id: UUID) -> None:
        with self.db() as session:
            session.execute(
                update(BotPrompt).where(BotPrompt.id == prompt_id).values(posted=True)
            )

    def _gather(self, installation: UUID) -> None:
        with self.db() as session:
            waiting = store.waiting_runs(session, installation)
        for run_id in waiting:
            if self._has(f"run:{run_id}"):
                continue
            card = self.runner.card(run_id)
            answers = card["choices"] or [None]
            buttons = [
                {"label": c or card["approve_label"], "approved": True, "choice": c}
                for c in answers
            ]
            buttons.append({"label": card["reject_label"], "approved": False})
            payload = {
                "title": card["title"],
                "lines": [*card["summary"], *(f"▶ {p}" for p in card["planned"])],
                "run_id": str(run_id),
                "buttons": buttons,
            }
            self._save(installation, f"run:{run_id}", payload)

        questions = self.runner.questions(installation)
        for question in questions:
            self._save(
                installation,
                f"ask:{installation}:{question.id}",
                _question_payload(question),
            )
        self._close_old(installation, questions)

    def _has(self, key: str) -> bool:
        with self.db() as session:
            found = session.scalar(select(BotPrompt.id).filter_by(key=key))
        return found is not None

    def _save(self, installation: UUID, key: str, payload: dict) -> None:
        with self.db() as session:
            session.execute(
                insert(BotPrompt)
                .values(installation_id=installation, key=key, payload=payload)
                .on_conflict_do_nothing(index_elements=["key"])
            )

    def _close_old(self, installation: UUID, questions: list[Question]) -> None:
        """끝난 실행은 결과를 한 번 알리고, 지나간 질문은 닫는다."""
        asking = {f"ask:{installation}:{q.id}" for q in questions}
        results = []
        with self.db() as session:
            rows = session.scalars(
                select(BotPrompt).where(
                    BotPrompt.installation_id == installation,
                    BotPrompt.status == "open",
                    ~BotPrompt.key.startswith("result:"),
                )
            ).all()
            for row in rows:
                if row.key.startswith("ask:"):
                    if row.key not in asking:
                        row.status = "closed"
                    continue
                run = store.get_run(session, UUID(row.payload["run_id"]))
                if run is not None and is_final(RunStatus(run.status)):
                    row.status = "closed"
                    results.append((run.id, run.status, row.payload["title"]))
        if not self.post_results:
            return
        for run_id, status, title in results:
            text = RESULT.get(RunStatus(status), str(status))
            self._save(
                installation, f"result:{run_id}", {"title": title, "lines": [text]}
            )

    # ---------- 답 받기 ----------

    def prompt(self, prompt_id: UUID) -> Prompt | None:
        """아직 답할 수 있는 것. 이 글로브의 것이 아니면 None."""
        with self.db() as session:
            row = session.get(BotPrompt, prompt_id, populate_existing=True)
            if row is None or row.status != "open":
                return None
            mine = session.get(AgentInstallation, row.installation_id)
            if mine is None or mine.workspace_id != self.workspace_id:
                return None
            return _prompt(row)

    def answer(
        self,
        prompt_id: UUID,
        button: int | None,
        by: str,
        fields: dict[str, str] | None = None,
        picks: list[str] | None = None,
    ) -> str:
        """누른 답을 전달하고 사용자에게 보여 줄 글을 돌려준다. by는 봇이 확인한 사람이다."""
        prompt = self.prompt(prompt_id)
        if prompt is None:
            return "이미 끝난 카드예요"
        with self.db() as session:
            row = session.get(BotPrompt, prompt_id)
            assert row is not None
            installation, payload = row.installation_id, row.payload
        chosen = None
        if button is not None:
            if not 0 <= button < len(prompt.buttons):
                return "없는 버튼이에요"
            chosen = prompt.buttons[button]
        try:
            if "run_id" in payload:
                if chosen is None:
                    return "없는 버튼이에요"
                status = self.runner.decide(
                    UUID(payload["run_id"]),
                    approved=chosen["approved"],
                    by=by,
                    choice=chosen.get("choice"),
                )
                said = RESULT.get(status, str(status))
            else:
                self.runner.submit(
                    installation,
                    {
                        "question": payload["question"],
                        "answer": chosen["answer"] if chosen else "picked",
                        "fields": fields or {},
                        "picks": picks or [],
                    },
                )
                said = "답을 받았어요"
        except AlreadyDecided:
            return "이미 답한 카드예요"
        except ResumeUnavailable:
            return "멈춘 곳을 찾지 못해 이어서 할 수 없어요"
        except InvalidInput as error:
            return f"⚠️ {error}"
        # 답한 에이전트의 다음 일과, 다른 에이전트에게 맡긴 일만 이어서 한다.
        # 질문의 답은 submit이 이미 실행까지 했다. 또 돌리면 실패한 일을 곧바로 다시 한다
        if "run_id" in payload:
            self.work(installation)
        installed = self.installations()
        for name in self.follow_up:
            if (other := installed.get(name)) != installation:
                self.work(other)
        return said

    def submit(self, agent: str, payload: dict) -> str:
        """명령어로 들어온 요청을 접수하고 바로 실행한다."""
        installation = self.installations().get(agent)
        if installation is None:
            return "설치되지 않은 에이전트예요"
        try:
            self.runner.submit(installation, payload)
        except InvalidInput as error:
            return f"⚠️ {error}"
        return "접수했어요. 잠시 뒤 카드가 올라와요"

    def overview(self, agent: str) -> list[str]:
        installation = self.installations().get(agent)
        if installation is None:
            return ["설치되지 않은 에이전트예요"]
        return self.runner.overview(installation)

    def records(self, agent: str) -> list[str]:
        """최근 기록 카드가 있으면 요약하고, 없으면 overview를 돌려준다."""
        installation = self.installations().get(agent)
        if installation is None:
            return ["설치되지 않은 에이전트예요"]
        found = self.runner.agents[agent]
        if hasattr(found, "records"):
            _, ctx = self.runner._load(installation)
            items = found.records(ctx)
            if not items:
                return ["아직 기록이 없어요"]
            return [f"[{r.status}] {r.title} — {r.summary}" for r in items[:10]]
        return self.runner.overview(installation)

    def view(self, agent: str, query: dict[str, str] | None = None) -> list[str]:
        """읽기 전용 view 결과를 Discord에 보여 줄 줄 목록으로 바꾼다."""
        installation = self.installations().get(agent)
        if installation is None:
            return ["설치되지 않은 에이전트예요"]
        found = self.runner.agents[agent]
        if not hasattr(found, "view"):
            return self.runner.overview(installation)
        _, ctx = self.runner._load(installation)
        try:
            data = found.view(ctx, query or {})
        except InvalidInput as error:
            return [f"⚠️ {error}"]
        if not data:
            return ["보여 줄 내용이 없어요"]
        if isinstance(data, dict):
            return [f"• {key}: {value}" for key, value in list(data.items())[:20]]
        return [str(data)]

    def work(self, installation: UUID | None) -> None:
        """새로 생긴 일을 시작한다. 실패해도 이미 받은 답은 그대로다."""
        if installation is None:
            return
        try:
            self.runner.run_pending(installation)
        except Exception as error:
            log.error("이어서 실행하지 못했습니다 (%s)", type(error).__name__)


def _question_payload(question: Question) -> dict:
    buttons: list[dict] = [
        {"label": label, "answer": value} for value, label in question.options.items()
    ]
    if question.fields:
        buttons.insert(0, {"label": "적기", "answer": "written", "form": True})
    return {
        "title": question.title,
        "lines": question.lines,
        "question": question.id,
        "buttons": buttons,
        "fields": question.fields,
        "picks": question.picks,
    }


def _prompt(row: BotPrompt) -> Prompt:
    p = row.payload
    return Prompt(
        row.id,
        p["title"],
        p["lines"],
        p.get("buttons", []),
        p.get("fields", {}),
        p.get("picks", []),
    )
