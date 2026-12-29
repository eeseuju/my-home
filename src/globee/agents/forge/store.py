"""접수, 정리, 넘기기, 삭제. 원문은 암호화해 두고 정리 결과를 저장할 때 같이 지운다.

키가 없으면 아무것도 하지 않고, 다른 키로 잠근 행은 읽지도 지우지도 않는다.
오류 문구에는 원문, 분류 문장, 키를 넣지 않는다.
"""

import hashlib
import hmac
import json
import os
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.llm import LLMRefusedError, OpenAILLM, open_llm
from globee.agents.forge.models import ForgeReport, ForgeSubmission, ForgeTodo
from globee.agents.forge.prompts import INSTRUCTIONS, user_text
from globee.agents.forge.rules import (
    HELP_MESSAGE,
    count_chars,
    is_risky,
    recheck_numbers,
    split_sentences,
)
from globee.agents.forge.schema import Extraction, clean_quip, is_unsafe, make_check
from globee.core.contract import Action, HandoffTarget, PlatformContext, Question
from globee.core.db import transaction
from globee.core.errors import (
    HandoffRefused,
    HandoffUnknown,
    InvalidInput,
    RejectedError,
)
from globee.core.models import Run
from globee.core.states import NEXT, RunStatus

# 24시간 약속. 삭제가 한 시간마다 돌아서 기준을 한 시간 당긴다
TODO_KEPT = timedelta(days=7)  # 체크한 할 일을 두는 기간
RAW_HOURS = 23
ANSWER_WAIT = timedelta(hours=24)  # 넘길지 묻고 기다리는 시간
STUCK = timedelta(minutes=10)  # 이보다 오래 "넘기는 중"이면 결과를 모르는 것이다
STAY = "여기서 계속"
SEOUL = ZoneInfo("Asia/Seoul")
_NOT_ASKED = "지금 묻는 질문이 아니에요"
_BAD_REQUEST = "올바른 요청이 아니에요"
_NOT_FOUND = "정리 결과를 찾을 수 없어요"

DB = Callable[[], AbstractContextManager[Session]]


class Keys:
    """.env의 키 두 개. FORGE_ENCRYPTION_KEY(잠금), FORGE_HMAC_KEY(지문)."""

    def __init__(self) -> None:
        secret = os.environ.get("FORGE_ENCRYPTION_KEY", "")
        mark = os.environ.get("FORGE_HMAC_KEY", "")
        try:
            self._fernet = Fernet(secret)
        except ValueError:
            raise RejectedError("제련소 암호화 키가 없거나 틀립니다") from None
        if len(mark) < 32:
            raise RejectedError("제련소 지문 키가 없거나 짧습니다")
        self._mark = mark.encode()
        self.key_id = self.fingerprint("key-id", secret)[:16]

    def fingerprint(self, *parts: str) -> str:
        return hmac.new(
            self._mark, "\n".join(parts).encode(), hashlib.sha256
        ).hexdigest()

    def encrypt(self, text: str) -> bytes:
        return self._fernet.encrypt(text.encode())

    def decrypt(self, data: bytes) -> str:
        try:
            return self._fernet.decrypt(data).decode()
        except InvalidToken:
            raise RejectedError("저장한 글을 풀 수 없습니다") from None


def accept(ctx: PlatformContext, payload: dict, db: DB = transaction) -> str:
    """글을 암호화해 접수하고 접수 ID를 돌려준다. 위험한 말은 저장하지 않는다."""
    text = payload.get("text")
    # 길이보다 먼저 본다. 10자가 안 되는 위험한 말에도 도움 안내가 나가야 한다
    if isinstance(text, str) and is_risky(text):
        raise InvalidInput(HELP_MESSAGE)
    if not isinstance(text, str) or not 10 <= len(text.strip()) <= 3000:
        raise InvalidInput("글은 10자 이상 3,000자 이하로 넣어 주세요")

    keys = Keys()
    installation_id = UUID(ctx.installation_id)
    input_key = keys.fingerprint(ctx.installation_id, " ".join(text.split()))
    received = payload.get("received") is True  # 넘기는 쪽이 붙이는 표시
    with db() as session:
        # "다시 실행"과 지운 접수의 실행까지 센다. 같은 번호가 있으면 core가 실행을 안 만든다
        latest = _latest_run(session, installation_id, input_key)
        row = None
        while row is None:  # 잠그려는 사이에 지워졌으면 새로 넣는다
            new_id = session.scalar(
                insert(ForgeSubmission)
                .values(
                    installation_id=installation_id,
                    input_key=input_key,
                    key_id=keys.key_id,
                    raw_text_enc=keys.encrypt(text),
                    attempt=latest.attempt + 1 if latest else 1,
                    received=received,
                )
                .on_conflict_do_nothing()
                .returning(ForgeSubmission.id)
            )
            if new_id:
                return str(new_id)

            # 같은 글을 다시 냈다
            row = session.scalars(
                select(ForgeSubmission)
                .filter_by(installation_id=installation_id, input_key=input_key)
                .with_for_update()
            ).one_or_none()
        if row.key_id != keys.key_id:
            raise RejectedError("이 글은 다른 키로 저장되어 있습니다")
        row.received = row.received or received
        report = session.execute(
            select(ForgeReport.id, ForgeReport.move_state).filter_by(
                submission_id=row.id
            )
        ).first()
        if report and report.move_state == "moved":
            raise InvalidInput("이미 다른 방으로 넘긴 글이에요")
        reopen = bool(
            report
            and report.move_state == "stayed"
            and latest
            and latest.status == RunStatus.SKIPPED
            and latest.attempt >= row.attempt
        )
        failed = False
        if latest and latest.status == RunStatus.FAILED:
            failed = latest.attempt >= row.attempt
        if latest and (failed or reopen):
            row.attempt = latest.attempt + 1
        if not report and (failed or row.raw_text_enc is None):
            row.raw_text_enc = keys.encrypt(text)
            row.created_at = func.now()
        return str(row.id)


def pending(installation_id: str, db: DB = transaction) -> list[dict]:
    """실행을 만들 접수. 지금 번호 이상의 실행이 있거나 넘기는 일이 안 끝났으면 뺀다."""
    keys = Keys()
    already_run = select(Run.id).where(
        Run.installation_id == ForgeSubmission.installation_id,
        Run.business_key == ForgeSubmission.input_key,
        Run.attempt >= ForgeSubmission.attempt,
    )
    with db() as session:
        rows = session.execute(
            select(
                ForgeSubmission.id, ForgeSubmission.input_key, ForgeSubmission.attempt
            )
            .outerjoin(ForgeReport, ForgeReport.submission_id == ForgeSubmission.id)
            .where(
                ForgeSubmission.installation_id == UUID(installation_id),
                ForgeSubmission.key_id == keys.key_id,
                ~already_run.exists(),
                or_(
                    ForgeSubmission.raw_text_enc.is_not(None),
                    ForgeReport.id.is_not(None),
                ),
                or_(
                    ForgeReport.move_state.is_(None),
                    ForgeReport.move_state == "stayed",
                ),
            )
            .order_by(ForgeSubmission.created_at)
        ).all()
    return [
        {
            "business_key": row.input_key,
            "attempt": row.attempt,
            "submission_id": str(row.id),
        }
        for row in rows
    ]


def extract(
    installation_id: str,
    submission_id: str,
    llm: Callable[[], OpenAILLM] = open_llm,
    db: DB = transaction,
    targets: Callable[[], list[HandoffTarget]] = list,
    days: int = 7,
) -> str:
    """원문을 정리해 저장하고 원문을 지운다. 정리 결과의 ID를 돌려준다.

    LLM이 답하지 못하면 오류가 그대로 올라가고(할 일 없음) 원문은 최대 24시간 남는다.
    """
    keys = Keys()
    mine = (
        ForgeSubmission.id == UUID(submission_id),
        ForgeSubmission.installation_id == UUID(installation_id),
        ForgeSubmission.key_id == keys.key_id,
    )
    with db() as session:
        report_id = _report_id(session, submission_id, keys)
        if report_id:  # 이미 정리했다. LLM을 다시 부르지 않는다
            return report_id
        found = session.execute(
            select(ForgeSubmission.raw_text_enc, ForgeSubmission.received).where(*mine)
        ).first()
    if found is None or found.raw_text_enc is None:
        raise RejectedError("정리할 원문이 없습니다")

    # LLM을 기다리는 동안에는 DB를 잡지 않는다. 넘겨받은 글은 다시 넘기자고 하지 않는다
    globes = [] if found.received else targets()
    body, excuse, counted, other = _analyze(
        keys.decrypt(found.raw_text_enc), llm, [globe.name for globe in globes]
    )

    with db() as session:  # 저장과 원문 삭제는 한 번에. 하나만 되는 일이 없다
        row = session.scalars(
            select(ForgeSubmission).where(*mine).with_for_update()
        ).one_or_none()
        report_id = _report_id(session, submission_id, keys)
        if report_id:
            return report_id
        if row is None or row.raw_text_enc is None:  # 그사이 삭제됐다
            raise RejectedError("정리할 원문이 없습니다")
        report = ForgeReport(
            installation_id=row.installation_id,
            submission_id=row.id,
            key_id=keys.key_id,
            body_enc=None if body is None else keys.encrypt(json.dumps(body)),
            excuse_chars=excuse,
            counted_chars=counted,
            safety_stop=body is None,
            delete_after=func.now() + timedelta(days=days),
        )
        # 넘긴 글이 받는 쪽 10자 기준에 못 미치면 묻지 않는다
        if body and other and len(_joined(body)) >= 10:
            report.move_state = "asked"
            report.move_target = UUID(globes[other - 1].id)
            report.move_at = datetime.now(UTC)
        session.add(report)
        row.raw_text_enc = None
        session.flush()
        return str(report.id)


def load_report(
    installation_id: str, report_id: str, db: DB = transaction
) -> tuple[ForgeReport, dict | None]:
    """(정리 결과의 행, 풀어 낸 본문). 안전 중단이거나 넘긴 글은 본문이 없다."""
    keys = Keys()
    with db() as session:
        report = session.scalars(
            select(ForgeReport)
            .filter_by(
                id=UUID(report_id),
                installation_id=UUID(installation_id),
                key_id=keys.key_id,
            )
            .execution_options(populate_existing=True)
        ).one_or_none()
    if report is None:
        raise RejectedError("정리 결과가 없습니다")
    return report, _body(report, keys)


def save_bill(
    installation_id: str,
    report_id: str,
    titles: list[str],
    blocks: int,
    db: DB = transaction,
) -> None:
    """고지서에 올린 할 일을 정리 본문에 함께 잠가 둔다. 거절해도 다시 볼 수 있다."""
    keys = Keys()
    with db() as session:
        report = session.scalars(
            select(ForgeReport)
            .filter_by(
                id=UUID(report_id),
                installation_id=UUID(installation_id),
                key_id=keys.key_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        body = None if report is None else _body(report, keys)
        if report is None or body is None:  # 그사이 삭제됐다
            raise RejectedError("정리 결과가 없습니다")
        body["bill"] = {"titles": titles, "blocks": blocks}
        report.body_enc = keys.encrypt(json.dumps(body))


def run_status(
    installation_id: str, submission_id: UUID, db: DB = transaction
) -> str | None:
    """이 정리의 가장 최근 실행 상태."""
    with db() as session:
        input_key = session.scalars(
            select(ForgeSubmission.input_key).filter_by(id=submission_id)
        ).one()
        latest = _latest_run(session, UUID(installation_id), input_key)
    return str(latest.status) if latest else None


def questions(ctx: PlatformContext, db: DB = transaction) -> list[Question]:
    """넘길지 묻는 것. 결과를 모르는 것은 같은 곳이나 여기서 계속만 고른다."""
    with db() as session:
        rows = session.execute(
            select(ForgeReport, ForgeSubmission.created_at)
            .join(ForgeSubmission, ForgeSubmission.id == ForgeReport.submission_id)
            .where(*_waiting(UUID(ctx.installation_id), Keys()))
            .order_by(ForgeSubmission.created_at)
            .execution_options(populate_existing=True)
        ).all()
    if not rows:
        return []
    targets = ctx.handoff_targets()
    found = []
    for report, created_at in rows:
        choices = _choices(report, targets)
        about = f"[{created_at.astimezone(SEOUL):%m/%d %H:%M}에 넣은 글] "
        if report.move_state == "moving":
            text = "넘어갔는지 확실하지 않아요. 이미 넘어갔을 수 있어요. 어떻게 할까요?"
        else:
            text = "다른 방 이야기 같아요. 넘길까요?"
            suggested = [n for n, g in choices.items() if g == str(report.move_target)]
            if suggested:
                text = f"'{suggested[0]}' 이야기 같아요. 넘길까요?"
        options = [*choices, STAY]
        found.append(
            Question(
                _question_id(report),
                about + text,
                options={choice: choice for choice in options},
            )
        )
    return found


def answer(ctx: PlatformContext, payload: dict, db: DB = transaction) -> str:
    """넘길지의 답. 상태를 먼저 잡아 두 번 와도 한 번만 넘긴다."""
    keys = Keys()
    installation_id = UUID(ctx.installation_id)
    question_id, chosen = payload.get("question"), payload.get("answer")
    try:
        report_id = UUID(str(question_id).split(":")[0])
    except ValueError:
        raise InvalidInput(_NOT_ASKED) from None
    with db() as session:
        locked = _lock(session, report_id, *_waiting(installation_id, keys))
        if locked is None or _question_id(locked[1]) != question_id:
            raise InvalidInput(_NOT_ASKED)
        row, report = locked
        choices = _choices(report, ctx.handoff_targets())
        if chosen != STAY and chosen not in choices:
            raise InvalidInput("고를 수 없는 답이에요")
        submission_id = report.submission_id
        claimed = datetime.now(UTC)
        report.move_at = claimed
        if chosen == STAY:
            report.move_state = "stayed"
            latest = _latest_run(session, installation_id, row.input_key)
            row.attempt = max(row.attempt, latest.attempt + 1 if latest else 1)
            return str(submission_id)
        report.move_state = "moving"
        report.move_target = UUID(choices[str(chosen)])
        target = choices[str(chosen)]
        body = _body(report, keys)
        assert body is not None  # 묻는 중인 정리에는 본문이 있다

    def finish(**values: Any) -> None:
        """내가 잡은 그대로일 때만 바꾼다."""
        with db() as session:
            session.execute(
                update(ForgeReport)
                .where(
                    ForgeReport.id == report_id,
                    ForgeReport.move_state == "moving",
                    ForgeReport.move_at == claimed,
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )

    try:  # 내 트랜잭션 밖에서 부른다
        ctx.handoff(target, {"text": _joined(body), "received": True})
    except HandoffRefused:
        finish(move_state="asked", move_target=None, move_at=datetime.now(UTC))
        raise
    except HandoffUnknown:
        finish(move_at=claimed - STUCK)  # 바로 다시 물을 수 있게 한다
        raise InvalidInput(
            "넘어갔는지 확실하지 않아요. 이미 넘어갔을 수 있어요"
        ) from None
    # 원래 글을 지우고 언제 어디로 넘겼는지만 남긴다
    finish(
        move_state="moved",
        move_at=datetime.now(UTC),
        body_enc=None,
        delete_after=None,
        kept=False,  # 묻는 동안 보관했어도 본문이 없으면 일기가 아니다
    )
    return str(submission_id)


def manage(
    ctx: PlatformContext, payload: dict, db: DB = transaction, days: int = 7
) -> str:
    """일기로 보관(keep), 보관 풀기(unkeep), 직접 지우기(delete)."""
    action = payload.get("action")
    try:
        report_id = UUID(str(payload.get("report")))
    except ValueError:
        raise InvalidInput(_BAD_REQUEST) from None
    if action not in ("keep", "unkeep", "delete"):
        raise InvalidInput(_BAD_REQUEST)
    keys = Keys()
    installation_id = UUID(ctx.installation_id)
    with db() as session:
        locked = _lock(
            session,
            report_id,
            ForgeReport.installation_id == installation_id,
            ForgeReport.key_id == keys.key_id,
        )
        if locked is None:
            raise InvalidInput(_NOT_FOUND)
        row, report = locked
        handed = report.move_state in ("moving", "moved")
        if action == "keep":
            if report.safety_stop:
                raise InvalidInput("안전 중단한 글은 보관할 수 없어요")
            if handed:
                raise InvalidInput("넘겼거나 넘기는 중인 글은 보관할 수 없어요")
            report.kept = True
            report.delete_after = None
        elif action == "unkeep":
            if report.kept:  # 보관하지 않은 글의 기한은 늘리지 않는다
                report.kept = False
                report.delete_after = func.now() + timedelta(days=days)
        else:
            # 넘긴 표시는 같은 글을 다시 받지 않게 막는다
            if handed:
                raise InvalidInput("넘겼거나 넘기는 중인 글은 지울 수 없어요")
            unfinished = session.scalars(
                select(Run.status).where(
                    Run.installation_id == installation_id,
                    Run.business_key == row.input_key,
                    Run.status.in_(list(NEXT)),
                )
            ).all()
            if RunStatus.WAITING_APPROVAL in unfinished:
                raise InvalidInput("고지서를 먼저 거절해 주세요")
            if unfinished:
                raise InvalidInput("아직 처리 중이에요. 끝난 뒤에 지워 주세요")
            session.delete(report)
            session.flush()  # 정리 행이 접수 행을 가리켜서 먼저 지운다
            deleted = row.input_key
            session.delete(row)
    if action == "delete":  # 멈춘 지점에 남은 할 일 제목도 지운다
        ctx.forget(deleted)
    return str(report_id)


def local_todo_action(installation_id: str, db: DB = transaction) -> Action:
    """Todoist 대신 앱에 저장하는 "todo.create_task". ID는 줄의 ID다."""
    mine = UUID(installation_id)

    def do(data: dict, marker: str) -> str:
        with db() as session:
            session.execute(
                insert(ForgeTodo)
                .values(
                    installation_id=mine,
                    marker=marker,
                    title=data["title"],
                    due_at=datetime.fromisoformat(data["due"]),
                )
                .on_conflict_do_nothing()
            )
        return find(marker) or ""

    def find(marker: str) -> str | None:
        with db() as session:
            found = session.scalar(
                select(ForgeTodo.id).filter_by(installation_id=mine, marker=marker)
            )
        return str(found) if found else None

    def undo(external_id: str) -> None:
        with db() as session:
            session.execute(
                delete(ForgeTodo).where(
                    ForgeTodo.installation_id == mine,
                    ForgeTodo.id == UUID(external_id),
                )
            )

    def verify(external_id: str) -> bool:
        with db() as session:
            return (
                session.scalar(
                    select(ForgeTodo.id).filter_by(
                        installation_id=mine, id=UUID(external_id)
                    )
                )
                is not None
            )

    return Action("todo.create_task", do, undo, verify, find)


def list_todos(installation_id: str, db: DB = transaction) -> list[dict]:
    with db() as session:
        rows = session.scalars(
            select(ForgeTodo)
            .filter_by(installation_id=UUID(installation_id))
            .order_by(ForgeTodo.created_at, ForgeTodo.marker)
        )
        return [
            {
                "id": str(row.id),
                "title": row.title,
                "due": row.due_at and row.due_at.astimezone(SEOUL).isoformat(),
                "done": row.done_at is not None,
            }
            for row in rows
        ]


def check_todo(
    installation_id: str, todo_id: UUID, done: bool, db: DB = transaction
) -> bool:
    """없는 할 일이면 False. 이미 체크한 것을 다시 체크해도 지울 날은 그대로다."""
    with db() as session:
        found = session.execute(
            update(ForgeTodo)
            .where(
                ForgeTodo.installation_id == UUID(installation_id),
                ForgeTodo.id == todo_id,
            )
            .values(
                done_at=func.coalesce(ForgeTodo.done_at, func.now()) if done else None
            )
            .returning(ForgeTodo.id)
            .execution_options(synchronize_session=False)
        ).first()
    return found is not None


def purge(installation_id: str, db: DB = transaction) -> None:
    """기한 지난 원문과 정리를 지운다. 일기(kept)와 넘긴 기록은 남긴다.

    지우는 데는 키가 필요 없어서, 키를 바꾸거나 없애도 옛 글이 남지 않는다.
    """
    installation = UUID(installation_id)
    with db() as session:
        session.execute(  # 체크한 할 일만 지운다. 안 한 것은 계속 둔다
            delete(ForgeTodo).where(
                ForgeTodo.installation_id == installation,
                ForgeTodo.done_at < func.now() - TODO_KEPT,
            )
        )
        session.execute(
            update(ForgeSubmission)
            .where(
                ForgeSubmission.installation_id == installation,
                ForgeSubmission.created_at < func.now() - timedelta(hours=RAW_HOURS),
            )
            .values(raw_text_enc=None)
            .execution_options(synchronize_session=False)
        )
        session.execute(
            update(ForgeReport)
            .where(
                ForgeReport.installation_id == installation,
                ForgeReport.move_state.in_(["asked", "moving"]),
                ForgeReport.move_at < datetime.now(UTC) - ANSWER_WAIT,
            )
            .values(move_state="stayed")
            .execution_options(synchronize_session=False)
        )
        old = session.scalars(
            delete(ForgeReport)
            .where(
                ForgeReport.installation_id == installation,
                ~ForgeReport.kept,
                ForgeReport.move_state.is_distinct_from("moved"),
                ForgeReport.delete_after < func.now(),
            )
            .returning(ForgeReport.submission_id)
            .execution_options(synchronize_session=False)
        ).all()
        session.execute(
            delete(ForgeSubmission)
            .where(ForgeSubmission.id.in_(old))
            .execution_options(synchronize_session=False)
        )


def _lock(
    session: Session, report_id: UUID, *where: Any
) -> tuple[ForgeSubmission, ForgeReport] | None:
    """접수 행, 정리 행 순서로 잠근다. purge와 같은 순서라 서로 기다리다 멈추지 않는다.

    전제: report_days(1일 이상)가 RAW_HOURS보다 길다. 그래야 purge가 지울 정리의
    접수 행이 첫 UPDATE에서 먼저 잠긴다.
    """
    found = (ForgeReport.id == report_id, *where)
    row = session.scalars(
        select(ForgeSubmission)
        .where(ForgeSubmission.id.in_(select(ForgeReport.submission_id).where(*found)))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        return None
    report = session.scalars(
        select(ForgeReport)
        .where(*found)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    return None if report is None else (row, report)


def _latest_run(session: Session, installation_id: UUID, input_key: str):
    return session.execute(
        select(Run.attempt, Run.status)
        .filter_by(installation_id=installation_id, business_key=input_key)
        .order_by(Run.attempt.desc())
        .limit(1)
    ).first()


def _report_id(session: Session, submission_id: str, keys: Keys) -> str | None:
    found = session.scalar(
        select(ForgeReport.id).filter_by(
            submission_id=UUID(submission_id), key_id=keys.key_id
        )
    )
    return str(found) if found else None


def _body(report: ForgeReport, keys: Keys) -> dict | None:
    if report.body_enc is None:
        return None
    return json.loads(keys.decrypt(report.body_enc))


def _joined(body: dict) -> str:
    """넘길 글. 남아 있는 문장을 순서대로 잇는다."""
    return "\n".join(text for text, _ in body["sentences"])


def _waiting(installation_id: UUID, keys: Keys) -> tuple:
    """답을 기다리는 정리: 묻는 중이거나, 넘기다가 오래 멈춘 것."""
    now = datetime.now(UTC)
    return (
        ForgeReport.installation_id == installation_id,
        ForgeReport.key_id == keys.key_id,
        ForgeReport.move_at > now - ANSWER_WAIT,
        or_(
            ForgeReport.move_state == "asked",
            and_(
                ForgeReport.move_state == "moving", ForgeReport.move_at <= now - STUCK
            ),
        ),
    )


def _question_id(report: ForgeReport) -> str:
    assert report.move_at is not None
    return f"{report.id}:{int(report.move_at.timestamp() * 1_000_000)}"


def _choices(report: ForgeReport, targets: list[HandoffTarget]) -> dict[str, str]:
    """{화면에 보일 이름: 글로브 번호}. 같은 이름은 번호 앞 4자리로 구별한다."""
    names = Counter([globe.name for globe in targets] + [STAY])
    found = {
        globe.name if names[globe.name] == 1 else f"{globe.name} ({globe.id[:4]})": (
            globe.id
        )
        for globe in targets
    }
    if report.move_state == "moving":  # 결과를 모르면 같은 곳에만 다시 넘긴다
        return {n: g for n, g in found.items() if g == str(report.move_target)}
    return found


def _analyze(
    raw: str, llm: Callable[[], OpenAILLM], globes: list[str]
) -> tuple[dict | None, int, int, int]:
    """(정리 결과, 핑계 글자 수, 계산에 넣는 글자 수, 다른 글로브 번호).

    안전 중단이면 정리 결과가 None이다.
    """
    stop = None, 0, 0, 0
    if is_risky(raw):  # 접수 뒤에 규칙이 늘었을 수 있다
        return stop
    sentences = split_sentences(raw)
    recheck = recheck_numbers(sentences)
    try:
        result = llm().extract(
            INSTRUCTIONS,
            user_text(sentences, recheck, globes),
            Extraction,
            check=make_check(raw, len(sentences), recheck, len(globes)),
        )
    except LLMRefusedError:
        return stop
    if is_unsafe(result):
        return stop
    kinds = {label.no: label.kind for label in result.labels}
    labelled: list[tuple[str, str]] = [
        (text, kinds[no]) for no, text in enumerate(sentences, 1)
    ]
    excuse, counted = count_chars(labelled)
    body = {
        "sentences": labelled,
        "keep": result.keep,
        "problem": result.problem,
        "try_next": result.try_next,
        "candidates": [candidate.steps for candidate in result.candidates],
        "quip": clean_quip(result),
    }
    return body, excuse, counted, result.other_globe
