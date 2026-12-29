"""번역 요정. 고객 메일의 음성·영상을 받아써서 한국어와 영어로 옮긴다.

여기서는 메일을 찾고 묻기만 한다. 오래 걸리는 받기, 받아쓰기, 번역은 worker.py가 한다.
밖에는 쓰지 않는다. 결과는 노트북의 폴더에만 저장한다.
"""

import hashlib
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from globee.adapters.gmail import Gmail, open_gmail
from globee.adapters.google_login import LoginNeeded
from globee.adapters.shared_files import (
    SharedFiles,
    drive_id,
    is_dropbox,
    naver_id,
    open_shared_files,
)
from globee.agents.translator import local, rules, store
from globee.agents.translator.models import TranslatorJob
from globee.core.contract import (
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Question,
    Record,
)
from globee.core.db import transaction
from globee.core.errors import Busy, InvalidInput, LookupUnavailable
from globee.core.outbox import SEOUL
from globee.core.states import RunStatus

ASK_LANGUAGE = {"ko": "한국어", "en": "영어", "ko,en": "둘 다"}
STOP = {"stop": "안 할래요"}
MAX_FAILED = 3  # 이만큼 못 읽으면 Gmail이 안 되는 것으로 보고 멈춘다
LOGIN_LOST = (
    "🔑 Gmail 로그인이 풀려서 새 메일을 못 봐요. 노트북에서"
    " `uv run --env-file .env python -m globee.adapters.google_login`을"
    " 실행해 주세요."
)


class TranslatorConfig(AgentConfig):
    days: int = Field(default=7, ge=1, le=30)  # 며칠 전 메일까지 볼지


class TranslatorState(TypedDict, total=False):
    item: dict


class TranslatorAgent:
    name = "translator"
    title = "번역 요정"
    schedule: str | None = None  # 메일도 worker가 본다. API 서버 없이 쓸 수 있다
    run_on_accept = False  # 답을 받으면 worker가 이어서 한다
    config_model: type[BaseModel] = TranslatorConfig
    # 실행은 Gmail 로그인이 풀렸을 때만 생긴다. 나머지는 모두 질문 카드로 알린다
    notices: dict[RunStatus, str] = {RunStatus.FAILED: LOGIN_LOST}

    def __init__(
        self,
        gmail: Callable[[], Gmail] = open_gmail,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        shared: Callable[[], SharedFiles] = open_shared_files,
        now: Callable[[], datetime] = lambda: datetime.now(SEOUL),
        folder: Callable[[], Path] = local.base_folder,
    ) -> None:
        self.gmail, self.db, self.shared, self.now = gmail, db, shared, now
        self.folder = folder
        self.passed: set[str] = set()  # 묻지 않고 넘긴 스팸

    # ---------- 메일 찾기 ----------

    def erase(self, ctx: PlatformContext) -> None:
        """작업 기록의 내용을 비운다. 줄까지 지우면 같은 메일을 다시 물어서 번호는 남긴다.

        노트북의 작업 폴더와 Gmail은 건드리지 않는다.
        """
        with self.db() as session:
            jobs = session.scalars(
                select(TranslatorJob)
                .where(TranslatorJob.installation_id == UUID(ctx.installation_id))
                .with_for_update()
            ).all()
            if any(job.status == "working" for job in jobs):
                raise Busy("번역 중인 일이 있어요. 끝난 뒤에 지워 주세요")
            for job in jobs:
                job.status, job.files, job.summary = "closed", [], []
                job.step, job.error = "", ""

    def collect(self, ctx: PlatformContext) -> list[dict]:
        """새 메일을 질문 카드로 만든다. 로그인이 풀렸을 때만 실행을 만들어 하루 한 번 알린다."""
        try:
            self._scan(ctx)
        except LoginNeeded:
            return [{"day": f"{self.now():%Y-%m-%d}"}]
        return []

    def _scan(self, ctx: PlatformContext) -> None:
        mine = UUID(ctx.installation_id)
        gmail = self.gmail()
        # 내가 보낸 답장은 빼지만, 받은 의뢰를 나에게 다시 보낸 메일은 본다
        found = gmail.search(rules.mail_query(ctx.config.days))
        to_myself = gmail.search(
            f"newer_than:{ctx.config.days}d from:me to:me -in:drafts"
        )
        # 처음 보는 고객의 메일은 스팸함에 들어가기도 한다
        spam = set(gmail.search(f"in:spam newer_than:{ctx.config.days}d"))
        spam -= {*found, *to_myself}
        ids = list(dict.fromkeys([*found, *to_myself, *sorted(spam - self.passed)]))
        with self.db() as session:
            known = store.known_mails(session, mine, ids)
        failed = 0
        for mail_id in reversed(ids):  # 먼저 온 메일부터 묻는다
            if mail_id in known:
                continue
            try:
                self._read(gmail, mine, mail_id, mail_id in spam)
            except LoginNeeded:
                raise
            except LookupUnavailable:
                # 한 통이 안 읽혀도 뒤의 의뢰는 본다. 못 읽은 것은 다음에 다시 본다
                failed += 1
                if failed == MAX_FAILED:
                    raise

    def _read(self, gmail: Gmail, mine: UUID, mail_id: str, spam: bool) -> None:
        """스팸은 음성이나 영상이 있는 것이 분명할 때만 묻는다."""
        mail = gmail.read(mail_id)
        with self.db() as session:
            asked = store.asked_links(session, mine)
        names = [a.name for a in mail.attachments if rules.is_wanted(a.name)]
        files = [f"첨부 {len(names)}개"] if names else []
        links = []
        for key, link in find_links(mail.text).items():
            if key in asked:
                continue
            shown, inside = self._look(link, mail.text)
            if shown and (inside or not spam):
                links.append(key)
                files.append(shown)
                names += inside
        if spam:
            if not any(rules.is_media(name) for name in names):
                # DB에 적지 않아야 받은편지함으로 옮겼을 때 다시 본다
                self.passed.add(mail_id)
                return
            files = [f"{one} (⚠️ 스팸함에서 찾았어요)" for one in files]
        job_id = uuid4()
        if files:  # 카드보다 먼저 적어야 봇이 올릴 때 읽을 수 있다
            request = local.Request(
                sender=f"{mail.name} ({mail.sender})" if mail.name else mail.sender,
                subject=mail.subject or "(제목 없음)",
                preview=mail.preview,
                files=names,
            )
            local.save(self.folder(), job_id, request)
        with self.db() as session:
            if files:
                store.add(
                    session,
                    mine,
                    mail_id,
                    "found",
                    id=job_id,
                    files=files[:50],
                    links=links,
                )
            else:  # 다시 읽지 않게 ID만 적는다
                store.add(session, mine, mail_id, "ignored")

    def _look(self, link: str, text: str) -> tuple[str, list[str]]:
        """(종류와 개수, 파일 이름). 음성이나 영상이 아닌 것이 분명하면 비어 있다."""
        if naver_id(link):
            where = "네이버 대용량 첨부"
            title = rules.link_title(text, link)
            names = [title] if title else None
        else:
            where = "구글 드라이브" if drive_id(link) else "Dropbox"
            names = self.shared().names(link)
        if names is None:  # 공유를 빠뜨린 의뢰일 수 있어서 버리지 않고 묻는다
            return f"{where} 링크 (안의 파일은 아직 몰라요)", []
        media = [n for n in names if rules.is_wanted(n)]
        return (f"{where} {len(media)}개", media) if media else ("", [])

    def business_key(self, item: dict) -> str:
        return f"login:{item['day']}"

    # ---------- 묻고 답 받기 ----------

    def questions(self, ctx: PlatformContext) -> list[Question]:
        with self.db() as session:
            jobs = store.listed(session, UUID(ctx.installation_id), *store.ASKING)
        return [_question(job) for job in jobs]

    def chat_lines(self, question_id: str) -> list[str]:
        """누가 어떤 일을 맡겼는지. 봇이 카드를 올릴 때만 부르고 DB에는 남지 않는다."""
        request = self._request(_read_question(question_id)[0])
        return local.lines(request) if request else []

    def _request(self, job_id: UUID) -> local.Request | None:
        """고객 정보는 이 요정만의 채널이 있을 때만 보인다. 공용 채널은 팀이 함께 본다."""
        if not os.environ.get("DISCORD_CHANNEL_ID_TRANSLATOR", "").strip().isdigit():
            return None
        return local.read(self.folder(), job_id)

    def _named(self, job: TranslatorJob) -> str:
        """화면에 바로 보여 줄 이름. DB에 저장할 글에는 _name을 쓴다."""
        request = self._request(job.id)
        if request is None:
            return _name(job)
        return local.plain(f"{request.subject} - {request.sender}", 100)

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        job_id, status, round_ = _read_question(payload.get("question"))
        answer = payload.get("answer")
        with self.db() as session:
            job = store.get(session, UUID(ctx.installation_id), job_id)
            if job is None or (job.status, job.round) != (status, round_):
                raise InvalidInput("이미 지나간 질문이에요")
            if answer not in _question(job).options:
                raise InvalidInput("고를 수 없는 답이에요")
            values: dict = {}
            if answer in ("stop", "seen"):
                new = "closed"
            else:
                new, values["round"] = "queued", round_ + 1
                values["step"] = "순서를 기다리는 중"
                if status == "asking":
                    values["targets"] = answer
            if not store.move(session, job_id, status, new, **values):
                raise InvalidInput("이미 지나간 질문이에요")
        if answer == "start":
            ctx.earn("start", f"start:{job_id}")
        return str(job_id)

    def overview(self, ctx: PlatformContext) -> list[str]:
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            working = store.listed(session, mine, "working")
            queued = store.listed(session, mine, "queued")
            waiting = store.listed(session, mine, *store.ASKING)
        lines = [f"⚙️ {self._named(job)}: {job.step}" for job in working]
        lines += [f"⏳ {self._named(job)}: 순서를 기다려요" for job in queued]
        lines += [f"🙋 {self._named(job)}: {_WAITING[job.status]}" for job in waiting]
        if queued and not working:
            lines.append("작업 프로그램이 켜져 있는지 확인해 주세요")
        return lines or ["지금 하는 번역이 없어요"]

    def records(self, ctx: PlatformContext) -> list[Record]:
        with self.db() as session:
            jobs = store.recent(session, UUID(ctx.installation_id))
        return [
            Record(
                id=str(job.id),
                title=self._named(job),
                summary=job.summary[0] if job.summary else job.step or job.error,
                status=_STATUS.get(job.status, "하는 중"),
                at=job.updated_at,
                items=job.summary[1:],
            )
            for job in jobs
        ]

    # ---------- 실행 (로그인 알림뿐이다) ----------

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        def tell(state: TranslatorState) -> dict:
            raise LoginNeeded("구글 로그인이 필요합니다")

        graph = StateGraph(TranslatorState)
        graph.add_node("tell", tell)
        graph.add_edge(START, "tell")
        graph.add_edge("tell", END)
        return graph

    def approval_card(self, state: TranslatorState) -> ApprovalCard:
        raise NotImplementedError("밖에 쓰지 않아서 승인 카드가 없다")

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        return {}


_WAITING = {
    "found": "시작할지 물었어요",
    "asking": "어느 말로 번역할지 물었어요",
    "failed": "다시 할지 물었어요",
    "done": "다 됐어요. 확인해 주세요",
}
_STATUS = {"done": "완료", "closed": "끝", "failed": "실패"}


def find_links(text: str) -> dict[str, str]:
    """받을 수 있는 링크. 해시 -> 주소."""
    found: dict[str, str] = {}
    for url in rules.find_urls(text):
        same = drive_id(url) or naver_id(url)
        if not same and is_dropbox(url):
            same = urlsplit(url).path
        if same:
            found.setdefault(hashlib.sha256(same.encode()).hexdigest()[:32], url)
    return found


def short_id(job: TranslatorJob) -> str:
    return str(job.id)[:8]


def _name(job: TranslatorJob) -> str:
    """고객을 알 수 없는 이름. 작업 폴더 이름의 끝과 같다."""
    return f"의뢰 {short_id(job)}"


def _question(job: TranslatorJob) -> Question:
    # 누가 보냈는지는 DB에 남기지 않고, 내 Gmail에서만 열리는 링크로 보여 준다
    mail = f"https://mail.google.com/mail/u/0/#all/{job.mail_id}"
    lines = [_name(job), f"✉️ [메일 열기]({mail})"]
    title, options = "", dict(STOP)
    if job.status == "found":
        title = "🎧 새 번역 작업이 왔어요. 시작할까요?"
        lines += [f"📎 {name}" for name in job.files[:10]]
        if len(job.files) > 10:
            lines.append(f"외 {len(job.files) - 10}개")
        options = {"start": "시작", **STOP}
    elif job.status == "asking":
        title = "🗣️ 한국어와 영어가 섞여 있어요. 어느 말로 번역할까요?"
        lines += job.summary
        options = {**ASK_LANGUAGE, **STOP}
    elif job.status == "failed":
        title = "🥲 번역을 끝내지 못했어요"
        lines.append(f"이유: {job.error}")
        options = {"retry": "다시 시도", **STOP}
    elif job.status == "done":
        title = "✨ 번역이 끝났어요"
        lines += [
            *job.summary,
            f"📁 번역작업 폴더에서 이름이 {short_id(job)}로 끝나는 폴더",
        ]
        options = {"seen": "확인했어요"}
    return Question(f"{job.id}:{job.status}:{job.round}", title, lines, options)


def _read_question(value: object) -> tuple[UUID, str, int]:
    try:
        job_id, status, round_ = str(value).split(":")
        return UUID(job_id), status, int(round_)
    except ValueError:
        raise InvalidInput("없는 질문이에요") from None
