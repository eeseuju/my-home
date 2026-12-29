"""5분마다 새 메일을 보고, 줄 선 번역을 하나씩 끝까지 한다. 오래 걸려서 봇과 따로 켠다.

단계마다 파일로 저장한다. 도중에 꺼지거나 실패해도 끝낸 단계는 다시 하지 않는다.
원문과 번역은 노트북의 작업 폴더에만 두고, DB와 로그에는 남기지 않는다.
"""

import json
import logging
import shutil
import time
import zipfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from globee.adapters.discord import open_discord
from globee.adapters.gmail import Gmail, open_gmail
from globee.adapters.google_login import LoginNeeded
from globee.adapters.llm import OpenAILLM, open_llm
from globee.adapters.media import NotMedia, extract_audio
from globee.adapters.shared_files import (
    LinkClosed,
    SharedFiles,
    free_path,
    open_shared_files,
    safe_name,
)
from globee.adapters.speech import Speech, SpeechUnavailable, open_speech
from globee.agents.translator import (
    LOGIN_LOST,
    TranslatorAgent,
    TranslatorConfig,
    find_links,
    local,
    rules,
    short_id,
    store,
    subtitles,
)
from globee.agents.translator.local import base_folder
from globee.agents.translator.models import TranslatorJob
from globee.agents.translator.review import review
from globee.agents.translator.schema import (
    LANGUAGE_NAME,
    TRANSLATE,
    Language,
    ReviewedBatch,
    ReviewedSegment,
    Segment,
    Transcript,
    TranslatedSegment,
    TranslationBatch,
)
from globee.core.connections import in_globe
from globee.core.contract import PlatformContext
from globee.core.db import transaction
from globee.core.errors import LookupUnavailable, RejectedError, RetryableError
from globee.core.outbox import SEOUL

log = logging.getLogger(__name__)
IDLE = 10  # 초
SCAN_EVERY = 300  # 초
DAYTIME = range(8, 23)  # 로그인 알림을 보내도 되는 시각
LLM_TIMEOUT = 180.0  # 긴 글을 번역해서 기본 30초로는 모자란다
MAX_ZIP = 10 * 1024**3
CONTEXT = 4  # 앞의 몇 구간을 함께 보여 줄지
KEPT = timedelta(days=30)  # 끝난 일의 작업 폴더를 두는 기간
SOURCE, WORK = "원본", "작업자료"


class CannotTranslate(Exception):
    """사용자에게 그대로 보여 줄 이유. 파일 내용은 넣지 않는다."""


def _tell(text: str) -> None:
    open_discord("translator").notify(text)


class Worker:
    def __init__(
        self,
        gmail: Callable[[], Gmail] = open_gmail,
        shared: Callable[[], SharedFiles] = open_shared_files,
        speech: Callable[[], Speech] = open_speech,
        llm: Callable[[], OpenAILLM] = open_llm,
        audio: Callable[[Path, Path], None] = extract_audio,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        folder: Callable[[], Path] = base_folder,
        agent: TranslatorAgent | None = None,
        tell: Callable[[str], None] = _tell,
        now: Callable[[], datetime] = lambda: datetime.now(SEOUL),
    ) -> None:
        self.gmail, self.shared, self.speech = gmail, shared, speech
        self.llm, self.audio, self.db, self.folder = llm, audio, db, folder
        self.agent = agent or TranslatorAgent(
            gmail=gmail, shared=shared, db=db, folder=folder
        )
        self.tell, self.now = tell, now
        self.told: date | None = None  # 로그인이 풀렸다고 알린 날

    def run_forever(self) -> None:
        with self.db() as session:
            store.requeue_stopped(session)
        next_scan = 0.0
        while True:
            if time.monotonic() >= next_scan:
                self.scan()
                next_scan = time.monotonic() + SCAN_EVERY
            try:
                worked = self.run_one()
            except Exception as error:  # DB가 잠깐 끊겨도 계속 돈다
                log.error("번역 작업을 가져오지 못함 (%s)", type(error).__name__)
                worked = False
            if not worked:
                time.sleep(IDLE)

    def scan(self) -> None:
        """새 메일을 질문 카드로 만든다. 실패하면 다음 차례에 다시 본다."""
        try:
            with self.db() as session:
                installed = store.installed(session)
            for mine, globe, config in installed:
                ctx = PlatformContext(
                    workspace_id=str(globe),
                    installation_id=str(mine),
                    config=TranslatorConfig(**config),
                )
                self._clean(mine)
                with in_globe(self.db, globe):
                    lost = bool(self.agent.collect(ctx))
                now = self.now()
                if lost and self.told != now.date() and now.hour in DAYTIME:
                    self.tell(LOGIN_LOST)
                    self.told = now.date()
        except Exception as error:
            log.error("새 메일을 보지 못함 (%s)", type(error).__name__)

    def _clean(self, installation: UUID) -> None:
        """끝난 지 30일 지난 일의 작업 폴더와 의뢰 정보를 지운다. 켜 둔 동안만 지운다.

        이 프로그램이 만든 모양(날짜 … 번호, 원본, 작업자료)의 폴더만 지운다.
        """
        with self.db() as session:
            jobs = store.closed_before(session, installation, self.now() - KEPT)
        base = self.folder()
        for job in jobs:
            for folder in base.glob(f"????-??-?? * {short_id(job)}"):
                if not folder.is_symlink() and all(
                    (folder / part).is_dir() for part in (SOURCE, WORK)
                ):
                    shutil.rmtree(folder, ignore_errors=True)
            (base / local.FOLDER / f"{job.id}.json").unlink(missing_ok=True)

    def run_one(self) -> bool:
        """기다리는 일이 없으면 False."""
        with self.db() as session:
            taken = store.take(session)
        if taken is None:
            return False
        job, globe = taken
        with in_globe(self.db, globe):
            try:
                self._work(job)
            except Exception as error:
                # 오류 문구에는 파일 이름이나 내용이 섞일 수 있어 종류만 남긴다
                log.error("번역 실패: %s (%s)", job.id, type(error).__name__)
                self._move(job, "failed", error=_reason(error))
        return True

    def _work(self, job: TranslatorJob) -> None:
        folder = self._find_folder(job) or self._new_folder(job)
        media = self._receive(job, folder)
        done: list[tuple[Path, Transcript]] = []
        for n, path in enumerate(media, 1):
            done.append((path, self._listen(job, folder, path, f"{n}/{len(media)}")))

        spoken_in = [rules.languages(transcript) for _, transcript in done]
        if any(mixed for _, mixed in spoken_in) and not job.targets:
            lines = [
                f"📎 {n}번째 파일: 주로 {LANGUAGE_NAME[main]}"
                for n, (main, mixed) in enumerate(spoken_in, 1)
                if mixed
            ]
            self._move(job, "asking", summary=lines[:10], step="답을 기다리는 중")
            return

        notes = 0
        for n, (path, transcript) in enumerate(done, 1):
            where = f"{n}/{len(done)}"
            notes += self._translate(job, folder, path, transcript, where)
        self._move(
            job, "done", summary=_summary([t for _, t in done], notes), step="끝"
        )

    # ---------- 받기 ----------

    def _find_folder(self, job: TranslatorJob) -> Path | None:
        """고객 이름이 든 폴더 이름은 DB에 적지 않고, 끝에 붙인 번호로 찾는다."""
        return next(self.folder().glob(f"* {short_id(job)}"), None)

    def _new_folder(self, job: TranslatorJob) -> Path:
        mail = self.gmail().read(job.mail_id)
        client = safe_name(mail.sender.partition("@")[0], 30)
        subject = safe_name(mail.subject or "제목 없음", 40)
        day = f"{self.now():%Y-%m-%d}"
        folder = self.folder() / f"{day} {client} {subject} {short_id(job)}"
        self.folder().mkdir(parents=True, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)  # 고객 파일이라 본인만 연다
        (folder / SOURCE).mkdir(exist_ok=True)
        (folder / WORK).mkdir(exist_ok=True)
        return folder

    def _receive(self, job: TranslatorJob, folder: Path) -> list[Path]:
        """다 받았다는 표시가 없으면 처음부터 다시 받는다."""
        source, mark = folder / SOURCE, folder / WORK / "받음"
        for path in _empty_in(source):  # 지난번에 빈 파일을 받았으면 다시 받는다
            path.unlink()
            mark.unlink(missing_ok=True)
        if not mark.exists():
            self._note(job, step="파일을 받는 중")
            # 원본에는 다 받은 뒤에만 옮긴다. 그래서 미리 있는 파일은 사람이 넣은 것이다
            if not _media_in(source):
                coming = folder / WORK / "받는중"
                shutil.rmtree(coming, ignore_errors=True)
                coming.mkdir()
                self._download(job, coming)
                for path in _media_in(coming):
                    path.replace(source / path.name)
                shutil.rmtree(coming, ignore_errors=True)
            mark.touch()
        found = _media_in(source)
        if not found:
            mark.unlink(missing_ok=True)
            raise CannotTranslate("음성이나 영상 파일을 찾지 못했어요")
        if _empty_in(source):
            raise CannotTranslate(
                "받은 파일이 비어 있어요(0바이트). 올리다가 끊긴 파일 같아요."
                " 다시 올린 파일을 받아 주세요"
            )
        return found

    def _download(self, job: TranslatorJob, source: Path) -> None:
        gmail = self.gmail()
        mail = gmail.read(job.mail_id)

        for attachment in mail.attachments:
            if rules.is_wanted(attachment.name):
                path = free_path(source, attachment.name)
                gmail.download(mail.id, attachment, path)
        for key, link in find_links(mail.text).items():
            if key in job.links:  # 카드로 물은 링크만 연다
                self.shared().download(link, source, rules.is_wanted)
        for path in list(source.glob("*.[zZ][iI][pP]")):
            _unzip(path, source)
            path.unlink()

    # ---------- 받아쓰기 ----------

    def _listen(
        self, job: TranslatorJob, folder: Path, path: Path, where: str
    ) -> Transcript:
        saved = folder / WORK / f"{path.name}.원문.json"
        if not saved.exists():
            self._note(job, step=f"받아쓰는 중 ({where})")
            wav = folder / WORK / f"{path.name}.wav"
            self.audio(path, wav)
            heard = self.speech().listen(wav)
            if not heard.words:
                raise CannotTranslate("말소리를 찾지 못했어요")
            transcript = Transcript(
                source_file=path.name,
                duration=heard.duration,
                segments=rules.make_segments(heard.words, heard.turns),
            )
            _write(saved, transcript.model_dump_json(indent=1))
            wav.unlink()
        transcript = Transcript.model_validate_json(saved.read_text(encoding="utf-8"))
        name = f"{_label(path)}_원문"
        if not (folder / f"{name}.srt").exists():
            subtitles.write(folder / name, transcript.segments)
        return transcript

    # ---------- 번역 ----------

    def _translate(
        self,
        job: TranslatorJob,
        folder: Path,
        path: Path,
        transcript: Transcript,
        where: str,
    ) -> int:
        """번역 파일을 만들고 확인할 곳의 수를 돌려준다."""
        targets = rules.targets_for(transcript, job.targets)
        issues: dict[int, str] = {}
        for target in targets:
            self._note(job, step=f"{LANGUAGE_NAME[target]}로 번역하는 중 ({where})")
            saved = folder / WORK / f"{path.name}.{target}.json"
            translated = self._sentences(transcript.segments, target, saved)
            self._note(job, step=f"번역문을 다듬는 중 ({where})")
            saved = folder / WORK / f"{path.name}.{target}.검토.json"
            reviewed = self._review(transcript.segments, translated, target, saved)
            found = {i: one.issue for i, one in reviewed.items() if one.issue}
            issues |= found
            tail = f"_{LANGUAGE_NAME[target]}" if len(targets) > 1 else ""
            name = f"{_label(path)}_번역{tail}"
            subtitles.write(
                folder / name,
                transcript.segments,
                {i: one.lines for i, one in reviewed.items()},
                found,
            )
        subtitles.write(
            folder / f"{_label(path)}_원문", transcript.segments, issues=issues
        )
        return len(issues)

    def _sentences(
        self, segments: list[Segment], target: Language, saved: Path
    ) -> dict[int, TranslatedSegment]:
        done: dict[int, TranslatedSegment] = {}
        if saved.exists():
            batch = TranslationBatch.model_validate_json(
                saved.read_text(encoding="utf-8")
            )
            done = {one.id: one for one in batch.segments}
        todo = [s for s in rules.to_translate(segments, target) if s.id not in done]
        if not todo:
            return done
        llm = self.llm()
        llm.timeout = LLM_TIMEOUT
        by_id = {s.id: s for s in segments}
        for sent in rules.batches(todo):
            before = [
                by_id[i] for i in range(sent[0].id - CONTEXT, sent[0].id) if i in by_id
            ]
            got = llm.extract(
                TRANSLATE.format(
                    target=LANGUAGE_NAME[target], limit=rules.LINE[target] * 2
                ),
                json.dumps(
                    {
                        "before": [_line(s) for s in before],
                        "segments": [_line(s) for s in sent],
                    },
                    ensure_ascii=False,
                ),
                TranslationBatch,
                check=lambda answer, sent=sent: rules.check_batch(sent, answer),  # type: ignore[misc]
            )
            done |= {one.id: one for one in got.segments}
            # 묶음마다 저장해서 실패해도 번역 비용을 다시 쓰지 않는다
            so_far = TranslationBatch(segments=list(done.values()))
            _write(saved, so_far.model_dump_json(indent=1))
        return done

    def _review(
        self,
        segments: list[Segment],
        translated: dict[int, TranslatedSegment],
        target: Language,
        saved: Path,
    ) -> dict[int, ReviewedSegment]:
        """번역과 같은 묶음으로 다듬고, 묶음마다 저장한다."""
        done: dict[int, ReviewedSegment] = {}
        if saved.exists():
            batch = ReviewedBatch.model_validate_json(saved.read_text(encoding="utf-8"))
            done = {one.id: one for one in batch.segments}
        todo = [s for s in segments if s.id in translated and s.id not in done]
        if not todo:
            return done
        llm = self.llm()
        llm.timeout = LLM_TIMEOUT
        for sent in rules.batches(todo):
            ids = range(sent[0].id - CONTEXT, sent[0].id)
            before = [done[i].lines for i in ids if i in done]
            noted = [one.issue for one in done.values() if one.issue]
            got = review(llm, sent, translated, target, before, noted)
            done |= {one.id: one for one in got}
            so_far = ReviewedBatch(segments=list(done.values()))
            _write(saved, so_far.model_dump_json(indent=1))
        return done

    # ---------- 기록 ----------

    def _note(self, job: TranslatorJob, **values) -> None:
        with self.db() as session:
            store.note(session, job.id, **values)

    def _move(self, job: TranslatorJob, new: str, **values) -> None:
        with self.db() as session:
            store.move(session, job.id, "working", new, **values)


def _line(segment: Segment) -> dict:
    return {"id": segment.id, "speaker": segment.speaker, "text": segment.text}


def _empty_in(folder: Path) -> list[Path]:
    return [path for path in _media_in(folder) if path.stat().st_size == 0]


def _media_in(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if rules.is_media(p.name))


def _label(path: Path) -> str:
    """결과 파일 이름의 앞부분. a.mp3와 a.mp4가 함께 오면 확장자까지 적는다."""
    same = [p for p in _media_in(path.parent) if p.stem == path.stem]
    return path.name.replace(".", "_") if len(same) > 1 else path.stem


def _write(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


def _unzip(path: Path, to: Path) -> None:
    """음성과 영상만 이름만 따서 꺼낸다. 압축 안의 폴더 경로는 쓰지 않는다."""
    try:
        with zipfile.ZipFile(path) as archive:
            media = [i for i in archive.infolist() if rules.is_media(i.filename)]
            if sum(i.file_size for i in media) > MAX_ZIP:
                raise CannotTranslate("압축 파일이 너무 커요")
            for info in media:
                target = free_path(to, info.filename.rpartition("/")[2])
                with archive.open(info) as inside, target.open("wb") as out:
                    while chunk := inside.read(1024 * 1024):
                        out.write(chunk)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise CannotTranslate(
            "압축 파일을 열지 못했어요. 암호가 있을 수 있어요"
        ) from None


def _summary(transcripts: list[Transcript], notes: int) -> list[str]:
    length = rules.spoken(sum(t.duration for t in transcripts))
    voices = max(len({s.speaker for s in t.segments if s.speaker}) for t in transcripts)
    who = f"화자 {voices}명" if voices else "화자 구분 없음"
    lines = [f"파일 {len(transcripts)}개 · {length} · {who}"]
    if notes:
        lines.append(f"확인할 곳 {notes}개 (txt에서 ❓를 찾아보세요)")
    return lines


def _reason(error: Exception) -> str:
    by_hand = "파일을 모두 직접 받아 작업 폴더의 '원본'에 넣고 다시 시도해도 돼요"
    if isinstance(error, CannotTranslate):
        return str(error)
    if isinstance(error, LoginNeeded):
        return "Gmail 로그인이 풀렸어요. google_login을 실행한 뒤 다시 시도해 주세요"
    if isinstance(error, LinkClosed):
        return f"링크가 만료됐거나 공유되지 않았어요. {by_hand}"
    if isinstance(error, NotMedia):
        return "소리를 꺼낼 수 없는 파일이에요"
    if isinstance(error, SpeechUnavailable):
        return str(error)
    if isinstance(error, PermissionError):
        return "결과 파일이 다른 프로그램에 열려 있어요. 닫고 다시 시도해 주세요"
    if isinstance(error, (LookupUnavailable, RetryableError)):
        return "외부 서비스에 잠깐 연결하지 못했어요"
    if isinstance(error, RejectedError):
        return "외부 서비스가 요청을 거절했어요"
    return f"예상하지 못한 문제예요 ({type(error).__name__})"
