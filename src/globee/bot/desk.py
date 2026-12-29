"""창구. 승인 카드, 질문, 결과를 Discord에 올릴 모양으로 만들고 누른 답을 실행에 전달한다.

Discord 라이브러리를 모른다. 그래서 봇 없이도 시험할 수 있다. 화면은 bot.py가 맡는다.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.llm import OpenAILLM, open_llm, use_model
from globee.core import settings, store, words
from globee.core.chat import SEVERAL, Choice, choose
from globee.core.contract import Agent, Question
from globee.core.db import transaction
from globee.core.errors import InvalidInput
from globee.core.models import AgentInstallation, BotPrompt, Run
from globee.core.outbox import is_quiet
from globee.core.runner import (
    AlreadyDecided,
    ResumeUnavailable,
    Runner,
    ViewUnavailable,
)
from globee.core.states import RunStatus, is_final

log = logging.getLogger(__name__)
SEOUL = ZoneInfo("Asia/Seoul")


@dataclass
class Prompt:
    """Discord에 올릴 것 하나."""

    id: UUID
    title: str
    lines: list[str]
    buttons: list[dict] = field(default_factory=list)  # {"label", ...답}
    fields: dict[str, str] = field(default_factory=dict)  # 누르면 뜨는 입력 칸
    picks: list[str] = field(default_factory=list)  # 여러 개 고르기
    message: int | None = None  # 새로 올리지 않고 고칠 Discord 글
    agent: str = ""  # 올릴 채널을 고른다
    channel: int | None = None  # message가 있는 채널. 없으면 공용 채널


class Desk:
    def __init__(
        self,
        runner: Runner,
        workspace_id: UUID,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        llm: Callable[[], OpenAILLM] = open_llm,
    ) -> None:
        self.runner, self.workspace_id, self.db = runner, workspace_id, db
        self.llm = llm

    def installations(self) -> dict[str, UUID]:
        with self.db() as session:
            rows = session.execute(
                select(AgentInstallation.agent, AgentInstallation.id).where(
                    AgentInstallation.workspace_id == self.workspace_id,
                    AgentInstallation.enabled,
                )
            )
            # 이 코드에 없는 에이전트는 맡지 않는다. outbox.py가 웹훅에서 빼는 기준과 같다
            return {agent: id_ for agent, id_ in rows if agent in self.runner.agents}

    # ---------- 올릴 것 ----------

    def beat(self) -> None:
        with self.runner.db() as session:
            words.load(session)
            use_model(settings.value(session, settings.LLM_MODEL, ""))
        with self.db() as session:
            store.beat_bot(session, self.workspace_id)

    def pending(self, now: time | None = None) -> list[Prompt]:
        """아직 올리지 않은 것. 올린 뒤 mark_posted를 불러야 다시 나오지 않는다.

        now를 주면 방해 금지 시간인 요정의 새 글은 남겨 둔다. 글 고치기는 소리가 안 난다.
        """
        for name, installation in self.installations().items():
            try:
                self._gather(installation, self.runner.agents[name])
            except Exception as error:  # 한 에이전트의 고장이 다른 에이전트를 막지 않게
                log.error("질문을 모으지 못했습니다 (%s)", type(error).__name__)
        with self.db() as session:
            rows = session.execute(
                select(BotPrompt, AgentInstallation.agent, AgentInstallation.config)
                .join(
                    AgentInstallation, AgentInstallation.id == BotPrompt.installation_id
                )
                .where(
                    AgentInstallation.workspace_id == self.workspace_id,
                    BotPrompt.status == "open",
                    ~BotPrompt.posted,
                    # 꺼진 요정의 카드와 질문은 올리지 않는다. 적어 둔 결과는 올린다
                    or_(
                        AgentInstallation.enabled,
                        BotPrompt.key.startswith("result:"),
                    ),
                )
                .order_by(BotPrompt.created_at)
            )
            return [
                replace(self._shown(row, name), agent=name)
                for row, name, config in rows
                if now is None
                or "message" in row.payload
                or name not in self.runner.agents
                or not is_quiet(self.runner.agents[name], config, now)
            ]

    def _shown(self, row: BotPrompt, agent: str) -> Prompt:
        """DB에 남기면 안 되는 말은 올리는 순간에만 붙인다."""
        prompt = _prompt(row)
        more = getattr(self.runner.agents.get(agent), "chat_lines", None)
        if more is None or "question" not in row.payload:
            return prompt
        try:
            return replace(
                prompt, lines=[*more(row.payload["question"]), *prompt.lines]
            )
        except Exception as error:  # 못 붙여도 카드는 올린다
            log.error("카드에 덧붙이지 못함 (%s)", type(error).__name__)
            return prompt

    def mark_posted(
        self, prompt_id: UUID, message: int | None = None, channel: int | None = None
    ) -> None:
        with self.db() as session:
            row = session.get(BotPrompt, prompt_id)
            assert row is not None
            row.posted = True
            if message is not None:
                # 채널 설정을 바꿔도 이 글을 찾아 고칠 수 있게 채널도 적는다
                where = {"channel": channel} if channel else {}
                row.payload = {**row.payload, "message": message, **where}

    def _gather(self, installation: UUID, agent: Agent) -> None:
        with self.db() as session:
            waiting = store.waiting_runs(session, installation)
        for run_id in waiting:
            if self._has(f"run:{run_id}"):
                continue
            card = self.runner.card(run_id)
            # 채팅방에 남으면 안 되는 값은 에이전트가 뺀다. 웹이 보는 카드는 그대로다
            if hide := getattr(agent, "chat_card", None):
                card = hide(card)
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
                _question_payload(question, getattr(agent, "typed_answers", False)),
            )
        self._close_old(installation, questions)

    def _has(self, key: str) -> bool:
        with self.db() as session:
            found = session.scalar(select(BotPrompt.id).filter_by(key=key))
        return found is not None

    def _save(self, installation: UUID, key: str, payload: dict) -> None:
        with self.db() as session:
            _insert(session, installation, key, payload)

    def _close_old(self, installation: UUID, questions: list[Question]) -> None:
        """끝난 실행은 결과를 한 번 알리고, 지나간 질문은 닫는다."""
        asking = {f"ask:{installation}:{q.id}" for q in questions}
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
                    # 닫기와 결과 적기를 같이 저장한다. 웹훅은 카드가 있으면 안 보낸다
                    row.status = "closed"
                    status = RunStatus(run.status)
                    text = words.RESULT.get(status, str(status))
                    result = {"title": row.payload["title"], "lines": [text]}
                    # 올린 카드가 있으면 그 글을 고친다. 직접 확인할 일은 새 글로 알린다
                    card = row.payload.get("message")
                    if card and status != RunStatus.MANUAL_REQUIRED:
                        kept = row.payload["lines"]
                        result["lines"] += [x for x in kept if not x.startswith("▶")]
                        result["message"] = card
                        if "channel" in row.payload:
                            result["channel"] = row.payload["channel"]
                    _insert(session, installation, f"result:{run.id}", result)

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
            return words.CLOSED
        with self.db() as session:
            row = session.get(BotPrompt, prompt_id)
            assert row is not None
            installation, payload = row.installation_id, row.payload
        chosen = None
        if button is not None:
            if not 0 <= button < len(prompt.buttons):
                return words.NO_BUTTON
            chosen = prompt.buttons[button]
        answer = chosen.get("answer") if chosen else "picked"
        if chosen and "answer" in chosen and answer is None:  # 적은 글이 곧 답
            answer, fields = (fields or {}).get("answer", ""), {}
        try:
            if "run_id" in payload:
                if chosen is None:
                    return words.NO_BUTTON
                status = self.runner.decide(
                    UUID(payload["run_id"]),
                    approved=chosen["approved"],
                    by=by,
                    choice=chosen.get("choice"),
                )
                said = words.RESULT.get(status, str(status))
            else:
                self.runner.submit(
                    installation,
                    {
                        "question": payload["question"],
                        "answer": answer,
                        "fields": fields or {},
                        "picks": picks or [],
                    },
                )
                said = words.ANSWERED
        except AlreadyDecided:
            return words.DECIDED
        except ResumeUnavailable:
            return words.CANNOT_RESUME
        except InvalidInput as error:
            return f"⚠️ {error}"
        # 답한 에이전트의 다음 일과, 맡긴 일을 받는 에이전트만 이어서 한다.
        # 질문의 답은 submit이 이미 실행까지 했다. 또 돌리면 실패한 일을 곧바로 다시 한다
        if "run_id" in payload:
            self.work(installation)
        for name, other in self.installations().items():
            takes = getattr(self.runner.agents[name], "runs_after_answer", False)
            if takes and other != installation:
                self.work(other)
        return said

    def submit(self, agent: str, payload: dict) -> str:
        """명령어로 들어온 요청을 접수하고 바로 실행한다."""
        installation = self.installations().get(agent)
        if installation is None:
            return words.NOT_INSTALLED
        before = self._runs(installation)
        try:
            # API 서버를 켜지 않아도 지난 카드가 닫혀야 다시 물을 수 있다
            self.runner.expire_approvals()
            existing = self.runner.existing(installation, payload)
            self.runner.submit(installation, payload)
        except InvalidInput as error:
            return f"⚠️ {error}"
        if existing:
            return _again(existing)
        # 카드가 올라오지 않을 요청이면 기다리게 하지 않고 이유를 알린다
        new = [
            run for id_, run in self._runs(installation).items() if id_ not in before
        ]
        if not any(status == RunStatus.WAITING_APPROVAL for status, _ in new):
            said = getattr(self.runner.agents[agent], "failed_says", {})
            for status, errors in new:
                if status == RunStatus.FAILED:
                    why = next((said[e] for e in errors if e in said), None)
                    if why:
                        return f"⚠️ {why}"
                    return words.ACCEPTED_FAILED
            if nothing := getattr(self.runner.agents[agent], "nothing_new", None):
                return nothing
        return words.ACCEPTED

    def recommend_workout(self) -> str:
        installation = self.installations().get("workout")
        if installation is None:
            return "이 글로브에 핏 글로비를 먼저 설치하고 켜 주세요."
        self.runner.expire_approvals()
        status, existing = self.runner.run_requested(installation)
        workout: Any = self.runner.agents["workout"]
        return workout.requested_says(status, existing)

    def _runs(self, installation: UUID) -> dict[UUID, tuple[str, list[str]]]:
        with self.db() as session:
            rows = session.execute(
                select(Run.id, Run.status, Run.errors).where(
                    Run.installation_id == installation
                )
            )
            return {id_: (status, list(errors)) for id_, status, errors in rows}

    def overview(self, agent: str) -> list[str]:
        installation = self.installations().get(agent)
        if installation is None:
            return [words.NOT_INSTALLED]
        return self.runner.overview(installation) or [words.NOTHING]

    def write(self, agent: str, text: str, fields: dict[str, str] | None = None) -> str:
        """입력 창에 적은 글을 그 에이전트가 받는 모양으로 접수한다."""
        extra = getattr(self.runner.agents.get(agent), "write_payload", None)
        if extra is None:
            return words.NO_WRITING
        command = getattr(self.runner.agents[agent], "write_command", {})
        filled = {  # 에이전트가 적은 칸만, 비운 것은 빼고 넘긴다
            key: value.strip()
            for key, value in (fields or {}).items()
            if key in command.get("fields", {}) and value.strip()
        }
        return self.submit(agent, {**extra, **filled, "text": text})

    def market(self, dong: str, house_type: str) -> list[str]:
        """동네 실거래 요약. 탐지견의 view를 읽기만 하고 판정에는 쓰지 않는다."""
        installation = self.installations().get("dog")
        if installation is None:
            return [words.NOT_INSTALLED]
        try:
            found = self.runner.view(
                installation, {"dong": dong, "house_type": house_type}
            )
        except InvalidInput as error:
            return [f"⚠️ {error}"]
        except ViewUnavailable:
            return [words.NO_MARKET]
        if found["status"] == "choose":
            return [found["message"], *found["candidates"][:20], words.MARKET_AGAIN]
        lines = [f"**{found['dong']} {found['house_type']}** ({found['period']})"]
        sides = (("매매", found["sale"]), ("전세(새 계약)", found["jeonse"]))
        for label, side in sides:
            per = f", ㎡당 {side['per_m2']:,}만원" if side["count"] else ""
            lines.append(f"{label} {side['count']}건{per}")
            for row in side["recent"]:
                floor = "" if row["floor"] is None else f" {row['floor']}층"
                lines.append(
                    f"- {row['month']} {row['dong']} {row['area']}㎡{floor}"
                    f" {row['amount']:,}만원"
                )
        if not found["sale"]["count"] and not found["jeonse"]["count"]:
            lines.append(words.NO_TRADES)
        lines.append(f"전세가율: {found['ratio_text']}")
        lines.append("※ 이미 신고된 거래로 낸 참고 값이에요. 매물 판정에는 쓰지 않아요")
        return lines

    def chat(self, text: str) -> str | None:
        """채널에 적은 말을 어느 일인지 골라 접수한다. 시킨 말이 아니면 None."""
        choice = choose(self.runner.agents, self.installations(), text, self.llm)
        if choice == SEVERAL:
            return words.ONE_AT_A_TIME
        if not isinstance(choice, Choice):
            return None
        said = self.submit(choice.agent, choice.payload)
        if said.startswith(
            ("⚠️", "📂")
        ):  # 거절과 지난 기록에는 작업 이름을 붙이지 않는다
            return said
        return f"{said} ({choice.job})"

    def records(self, agent: str | None = None) -> list[str]:
        """최근 기록 10개. 웹의 기록 화면과 같은 것을 읽는다."""
        found, failed = self.runner.records(self.workspace_id, agent)
        lines = [f"[{r['status']}] {r['title']} — {r['summary']}" for r in found[:10]]
        if failed:
            lines.append(words.UNREADABLE)
        return lines or [words.NO_RECORDS]

    def work(self, installation: UUID | None) -> None:
        """새로 생긴 일을 시작한다. 실패해도 이미 받은 답은 그대로다."""
        if installation is None:
            return
        try:
            self.runner.run_pending(installation)
        except Exception as error:
            log.error("이어서 실행하지 못했습니다 (%s)", type(error).__name__)


def _again(existing: dict) -> str:
    """이미 받은 매물을 다시 넣었을 때 하는 말."""
    day = datetime.fromisoformat(existing["checked_at"]).astimezone(SEOUL)
    said = f"📂 {day:%m/%d}에 받은 매물이에요."
    if existing["status"] == "ASKING":
        return f"{said} 아직 질문의 답을 기다려요"
    if not existing["can_recheck"]:
        return f"{said} 카드를 확인해 주세요"
    result = f" 결과는 {existing['result']}." if existing["result"] else ""
    said = f"{said}{result}\n{existing['notice']} 웹에서 '다시 검사하기'를 눌러 주세요"
    if existing["status"] == "REJECTED":
        return said
    return f"{said} (일정·할 일은 새로 만들지 않아요)"


def _insert(session: Session, installation: UUID, key: str, payload: dict) -> None:
    session.execute(
        insert(BotPrompt)
        .values(installation_id=installation, key=key, payload=payload)
        .on_conflict_do_nothing(index_elements=["key"])
    )


def _question_payload(question: Question, typed: bool) -> dict:
    buttons: list[dict] = [
        {"label": label, "answer": value} for value, label in question.options.items()
    ]
    fields = question.fields
    if fields:
        buttons.insert(0, {"label": "적기", "answer": "written", "form": True})
    # 적은 글이 곧 답인 버튼. 고를 것이 없으면 이것이 있어야 답할 수 있다
    elif typed or not (buttons or question.picks):
        buttons.append({"label": "직접 적기", "answer": None, "form": True})
        fields = {"answer": "답"}
    return {
        "title": question.title,
        "lines": question.lines,
        "question": question.id,
        "buttons": buttons,
        "fields": fields,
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
        p.get("message"),
        channel=p.get("channel"),
    )
