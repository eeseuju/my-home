"""메일 찾기부터 자막 파일까지. Gmail, 음성 인식, LLM만 가짜다."""

import zipfile
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from globee.adapters.gmail import Attachment, Mail
from globee.adapters.google_login import LoginNeeded
from globee.adapters.speech import Heard, Turn, Word
from globee.agents.translator import TranslatorAgent, TranslatorConfig, local
from globee.agents.translator.models import TranslatorJob
from globee.agents.translator.schema import (
    Checked,
    Issue,
    IssueBatch,
    Pick,
    Polished,
    PolishedBatch,
    TranslatedSegment,
    TranslationBatch,
)
from globee.agents.translator.worker import Worker
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput, LookupUnavailable, RetryableError

KOREAN = [
    Word(text="안녕하세요", start=0, end=2),
    Word(text="반갑습니다", start=2, end=4),
]
ENGLISH = [Word(text="Thank", start=6, end=7), Word(text="you.", start=7, end=9)]
TURNS = [Turn(speaker=1, start=0, end=5), Turn(speaker=2, start=5, end=10)]


class FakeGmail:
    def __init__(self, *mails):
        self.mails = {m.id: m for m in mails}
        self.reads = 0
        self.spam = set()

    def search(self, query):
        spam = query.startswith("in:spam")
        return [i for i in self.mails if (i in self.spam) == spam]

    def read(self, mail_id):
        self.reads += 1
        return self.mails[mail_id]

    def download(self, mail_id, attachment_id, to):
        to.write_bytes(b"media")


class FakeShared:
    def __init__(self):
        self.found, self.opened = None, []

    def names(self, link):
        return self.found

    def download(self, link, folder, wanted):
        self.opened.append(link)
        (folder / "회의.mp4").write_bytes(b"media")


class FakeSpeech:
    def __init__(self, words):
        self.words, self.calls = words, 0

    def listen(self, wav):
        self.calls += 1
        return Heard(10.0, self.words, TURNS)


class FakeLLM:
    timeout = 0.0

    def __init__(self):
        self.calls, self.broken = [], False

    def extract(self, instructions, text, schema, check=None):
        import json

        if self.broken:
            raise RetryableError("x")
        sent = json.loads(text)
        if schema is PolishedBatch:
            now = {one["id"]: one["lines"] for one in sent["subtitles"]}
            todo = [one["id"] for one in sent["todo"]]
            return schema(segments=[Polished(id=i, lines=now[i]) for i in todo])
        if schema is Checked:
            picks = [Pick(id=one["id"], option=1) for one in sent["options"]]
            return schema(problems=[], breaks=picks)
        if schema is IssueBatch:
            found = [Issue(id=s["id"], issue=s["memo"]) for s in sent["subtitles"]]
            return schema(issues=found)
        self.calls.append(text)
        got = TranslationBatch(
            segments=[
                TranslatedSegment(id=s["id"], text=f"옮김{s['id']}", note="이름 확인")
                for s in sent["segments"]
            ]
        )
        assert check(got) is None
        return got


def mail(id_="m1", sender="kim@corp.com", files=("회의.mp4",), text=""):
    return Mail(id_, sender, "인터뷰", text, [Attachment(f, "A") for f in files])


@pytest.fixture
def world(session, install, tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_CHANNEL_ID_TRANSLATOR", "1")

    @contextmanager
    def db():
        with session.begin_nested():
            yield session

    mine = install(agent="translator")
    from globee.core.models import AgentInstallation

    globe = session.get(AgentInstallation, mine).workspace_id
    earned = []
    ctx = PlatformContext(
        workspace_id=str(globe),
        installation_id=str(mine),
        config=TranslatorConfig(),
        earn=lambda reason, key: earned.append(key),
    )
    w = SimpleNamespace(
        gmail=FakeGmail(mail()),
        speech=FakeSpeech(KOREAN),
        shared=FakeShared(),
        llm=FakeLLM(),
        ctx=ctx,
        earned=earned,
        session=session,
        folder=tmp_path,
    )
    w.agent = TranslatorAgent(
        gmail=lambda: w.gmail,
        db=db,
        shared=lambda: w.shared,
        now=lambda: datetime(2027, 1, 2, 9),
        folder=lambda: tmp_path,
    )
    w.worker = Worker(
        gmail=lambda: w.gmail,
        shared=lambda: w.shared,
        speech=lambda: w.speech,
        llm=lambda: w.llm,
        audio=lambda source, to: to.write_bytes(b"wav"),
        db=db,
        folder=lambda: tmp_path,
    )

    def answer(value):
        [question] = w.agent.questions(ctx)
        w.agent.accept(ctx, {"question": question.id, "answer": value})
        return question

    def job():
        session.expire_all()
        return session.scalar(select(TranslatorJob))

    w.answer, w.job = answer, job
    w.where = lambda: next(p for p in tmp_path.iterdir() if p.name != local.FOLDER)
    return w


def text(path):
    return path.read_text(encoding="utf-8-sig")


def test_from_mail_to_subtitle_files(world):
    assert world.agent.collect(world.ctx) == []
    assert not world.worker.run_one()  # 승인 전에는 아무것도 받지 않는다
    assert "첨부 1개" in "".join(world.answer("start").lines)
    assert world.worker.run_one()

    job = world.job()
    assert job.status == "done", job.error
    folder = world.where()
    when = "00:00:00,000 --> 00:00:04,000\n"
    said = {"원문": "안녕하세요 반갑습니다\n", "번역": "옮김1\n"}
    for kind, line in said.items():
        marked = f"1 [❓ 이름 확인]\n{when}{line}"
        assert text(folder / f"회의_{kind}.txt") == marked
        # 자막 프로그램에 넣는 파일에는 이슈가 없다
        assert text(folder / f"회의_{kind}.srt") == f"1\n{when}{line}"
    assert len(list(folder.glob("*.*"))) == 4

    [card] = world.agent.questions(world.ctx)
    assert "확인할 곳 1개" in "".join(card.lines)
    world.answer("seen")
    assert world.agent.questions(world.ctx) == []
    assert len(world.earned) == 1


def test_shared_db_never_holds_client_details(world):
    world.speech = FakeSpeech(KOREAN + ENGLISH)
    world.agent.collect(world.ctx)
    seen = [world.answer("start")]
    world.worker.run_one()
    seen.append(world.answer("ko"))
    world.worker.run_one()
    seen += world.agent.questions(world.ctx)
    row = {c.name: getattr(world.job(), c.name) for c in TranslatorJob.__table__.c}
    everything = f"{seen} {row}"
    for private in ("kim", "corp.com", "인터뷰", "회의", "안녕하세요", "옮김"):
        assert private not in everything
    assert "kim 인터뷰" in world.where().name  # 노트북의 폴더에서는 알아볼 수 있다


def test_card_shows_who_asked_for_what_only_when_posted(world):
    request = mail()
    request.name, request.preview = "김민지", "금요일까지 [부탁](https://x.y) 드려요"
    world.gmail = FakeGmail(request)
    world.agent.collect(world.ctx)
    [question] = world.agent.questions(world.ctx)
    shown = "\n".join(world.agent.chat_lines(question.id))
    for said in ("김민지", "kim@corp.com", "인터뷰", "금요일까지", "회의.mp4"):
        assert said in shown
        assert said not in str(question)
    assert "[부탁](" not in shown and "https://" not in shown  # 가짜 링크가 안 된다
    assert "인터뷰" in world.agent.overview(world.ctx)[0]


def test_shared_channel_never_shows_the_client(world, monkeypatch):
    monkeypatch.delenv("DISCORD_CHANNEL_ID_TRANSLATOR")
    world.agent.collect(world.ctx)
    [question] = world.agent.questions(world.ctx)
    assert world.agent.chat_lines(question.id) == []
    assert "인터뷰" not in "".join(world.agent.overview(world.ctx))


@pytest.mark.parametrize("name, asked", [("회의.mp4", True), ("견적.pdf", False)])
def test_naver_big_attachment_is_asked(world, name, asked):
    link = "https://bigfile.mail.naver.com/download?fid=a%2Bb"
    text = f'<a href="{link}" title="{name} "style="x">{name}</a>'
    world.gmail = FakeGmail(mail(text=text, files=()))
    world.agent.collect(world.ctx)
    found = world.agent.questions(world.ctx)
    assert ["네이버 대용량 첨부 1개" in "".join(q.lines) for q in found] == [
        True
    ] * asked


def test_card_without_the_file_still_works(world):
    world.agent.collect(world.ctx)
    for file in (world.folder / local.FOLDER).iterdir():
        file.unlink()
    [question] = world.agent.questions(world.ctx)
    assert world.agent.chat_lines(question.id) == []
    assert "의뢰" in world.agent.overview(world.ctx)[0]


def test_mail_is_asked_once(world):
    world.agent.collect(world.ctx)
    world.agent.collect(world.ctx)
    assert world.gmail.reads == 1
    assert len(world.agent.questions(world.ctx)) == 1


LINK = "https://drive.google.com/file/d/abcdefghijk123/view"


def test_one_unreadable_mail_does_not_hide_the_next(world):
    world.gmail = FakeGmail(mail("new"), mail("bad"))
    whole = world.gmail.read

    def read(mail_id):
        if mail_id == "bad":
            raise LookupUnavailable("x")
        return whole(mail_id)

    world.gmail.read = read
    world.agent.collect(world.ctx)
    assert world.job().mail_id == "new"
    world.gmail.read = whole
    world.agent.collect(world.ctx)
    assert len(world.agent.questions(world.ctx)) == 2


def test_mail_without_media_is_ignored(world):
    world.gmail = FakeGmail(
        mail("a", files=("계약서.pdf",)), mail("b", files=(), text=LINK)
    )
    world.shared.found = ["계약서.pdf"]
    world.agent.collect(world.ctx)
    assert world.agent.questions(world.ctx) == []
    rows = world.session.scalars(select(TranslatorJob)).all()
    assert {r.status for r in rows} == {"ignored"}


@pytest.mark.parametrize("names", [["회의.mp4", "메모.pdf"], None])
def test_link_from_anyone_is_asked_then_opened(world, names):
    world.gmail = FakeGmail(mail(sender="new@gmail.com", files=(), text=LINK))
    world.shared.found = names
    world.agent.collect(world.ctx)
    assert not world.shared.opened  # 승인 전에는 받지 않는다
    card = "".join(world.answer("start").lines)
    assert "구글 드라이브" in card
    world.worker.run_one()
    assert world.shared.opened == [LINK]
    assert world.job().status == "done", world.job().error


def test_spam_is_asked_only_when_it_surely_has_media(world):
    world.gmail = FakeGmail(
        mail("s1"),
        mail("s2", files=("당첨.zip", "a.pdf")),
        mail("s3", files=(), text="https://www.dropbox.com/scl/fo/abc/h?rlkey=k"),
    )
    world.gmail.spam = {"s1", "s2", "s3"}
    world.agent.collect(world.ctx)
    [card] = world.agent.questions(world.ctx)
    assert "첨부 1개 (⚠️ 스팸함에서 찾았어요)" in "".join(card.lines)
    reads = world.gmail.reads
    world.agent.collect(world.ctx)
    assert world.gmail.reads == reads  # 넘긴 스팸을 자꾸 읽지 않는다

    world.gmail.spam = {"s1", "s2"}  # 받은편지함으로 옮기면 다시 본다
    world.agent.collect(world.ctx)
    assert len(world.agent.questions(world.ctx)) == 2


def test_reply_with_the_old_link_is_not_asked_again(world):
    world.shared.found = ["회의.mp4"]
    world.gmail = FakeGmail(mail("a", files=(), text=LINK))
    world.agent.collect(world.ctx)
    world.answer("stop")
    world.gmail = FakeGmail(mail("b", files=(), text=f"감사합니다\n> {LINK}"))
    world.agent.collect(world.ctx)
    assert world.agent.questions(world.ctx) == []


@pytest.mark.parametrize(
    ("choice", "files"),
    [
        ("ko", ["회의_번역.txt"]),
        ("ko,en", ["회의_번역_영어.txt", "회의_번역_한국어.txt"]),
    ],
)
def test_mixed_languages_ask_first(world, choice, files):
    world.speech = FakeSpeech(KOREAN + ENGLISH)
    world.agent.collect(world.ctx)
    world.answer("start")
    world.worker.run_one()
    assert list(world.answer(choice).options.values())[:3] == [
        "한국어",
        "영어",
        "둘 다",
    ]
    assert not world.llm.calls
    world.worker.run_one()
    assert world.job().status == "done", world.job().error
    assert world.speech.calls == 1  # 받아쓰기를 다시 하지 않는다
    folder = world.where()
    assert sorted(p.name for p in folder.glob("*번역*.txt")) == files
    assert text(folder / files[-1]) == (
        "1\n00:00:00,000 --> 00:00:04,000\n안녕하세요 반갑습니다\n"  # 이미 한국어인 말
        "\n2 [❓ 이름 확인]\n00:00:06,000 --> 00:00:09,000\n옮김2\n"
    )


def test_failure_can_be_retried_without_starting_over(world):
    world.agent.collect(world.ctx)
    world.answer("start")
    world.llm.broken = True
    world.worker.run_one()
    first = world.job().round
    assert world.job().status == "failed"
    world.llm.broken = False
    world.answer("retry")
    assert world.job().round == first + 1  # 다시 실패하면 새 카드가 올라간다
    world.worker.run_one()
    assert world.job().status == "done"
    assert world.speech.calls == 1


def test_half_received_files_are_not_taken_as_all(world):
    world.gmail = FakeGmail(mail(files=("a.mp4", "b.mp4")))
    world.agent.collect(world.ctx)
    world.answer("start")
    whole = world.gmail.download

    def cut(mail_id, attachment_id, to):
        if to.name == "b.mp4":
            raise RetryableError("x")
        whole(mail_id, attachment_id, to)

    world.gmail.download = cut
    world.worker.run_one()
    assert world.job().status == "failed"
    world.gmail.download = whole
    world.answer("retry")
    world.worker.run_one()
    assert world.speech.calls == 2


def test_file_put_in_by_hand_is_used(world):
    world.agent.collect(world.ctx)
    world.answer("start")
    world.gmail.download = lambda *a: (_ for _ in ()).throw(RetryableError("x"))
    world.worker.run_one()
    (world.where() / "원본" / "직접.mp3").write_bytes(b"x")
    world.answer("retry")
    world.worker.run_one()
    assert world.job().status == "done"


def test_zip_attachment_is_asked_and_opened(world):
    def zipped(mail_id, attachment, to):
        with zipfile.ZipFile(to, "w") as archive:
            archive.writestr("폴더/인터뷰.mp4", b"media")
            archive.writestr("견적.pdf", b"no")

    world.gmail = FakeGmail(mail(files=("자료.ZIP", "안내.pdf")))
    world.gmail.download = zipped
    world.agent.collect(world.ctx)
    assert "첨부 1개" in "".join(world.answer("start").lines)
    world.worker.run_one()
    assert world.job().status == "done", world.job().error
    assert [p.name for p in (world.where() / "원본").iterdir()] == ["인터뷰.mp4"]


def test_empty_file_is_explained_and_received_again(world):
    full = world.gmail.download
    world.gmail.download = lambda mail, attachment, to: to.write_bytes(b"")
    world.agent.collect(world.ctx)
    world.answer("start")
    world.worker.run_one()
    assert world.job().status == "failed"
    assert "비어 있어요" in world.job().error
    world.gmail.download = full  # 고객이 같은 자리에 다시 올렸다
    world.answer("retry")
    world.worker.run_one()
    assert world.job().status == "done", world.job().error


def test_same_name_different_type_get_their_own_documents(world):
    world.gmail = FakeGmail(mail(files=("a.mp4", "a.mp3")))
    world.agent.collect(world.ctx)
    world.answer("start")
    world.worker.run_one()
    names = {p.name for p in (world.where()).glob("*.txt")}
    assert names == {f"a_{e}_{k}.txt" for e in ("mp3", "mp4") for k in ("원문", "번역")}


def test_old_and_wrong_answers_are_refused(world):
    world.agent.collect(world.ctx)
    question = world.answer("start")
    for bad in (question.id, "x", None):
        with pytest.raises(InvalidInput):
            world.agent.accept(world.ctx, {"question": bad, "answer": "start"})


def test_lost_login_is_told_once_a_day(world):
    def closed():
        raise LoginNeeded("x")

    world.agent.gmail = closed
    [item] = world.agent.collect(world.ctx)
    assert world.agent.business_key(item) == "login:2027-01-02"


def test_worker_looks_for_mail_and_tells_lost_login_once(world):
    told, clock = [], [datetime(2027, 1, 2, 3)]
    world.worker.agent = world.agent
    world.worker.tell, world.worker.now = told.append, lambda: clock[0]
    world.worker.scan()
    assert len(world.agent.questions(world.ctx)) == 1

    def closed():
        raise LoginNeeded("x")

    world.agent.gmail = closed
    world.worker.scan()
    assert not told  # 새벽에는 알리지 않는다
    clock[0] = datetime(2027, 1, 2, 9)
    world.worker.scan()
    world.worker.scan()
    assert len(told) == 1


def test_overview_shows_the_step(world):
    world.agent.collect(world.ctx)
    assert "시작할지 물었어요" in world.agent.overview(world.ctx)[0]
    world.answer("start")
    assert "순서를 기다려요" in world.agent.overview(world.ctx)[0]
