"""봇이 누른 사람과 장소를 확인하는지. Discord에는 접속하지 않는다."""

import asyncio
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import discord
import pytest

from globee.agents import AGENTS
from globee.agents.dog import DogAgent
from globee.agents.dog.models import DogListing
from globee.bot import app
from globee.bot.app import Bot, make_modal, make_text, make_view, read_fields
from globee.bot.desk import Desk, Prompt
from globee.core import store, words
from globee.core.contract import Record
from globee.core.errors import RejectedError
from globee.core.models import AgentInstallation, Outbox, Workspace
from globee.core.runner import Runner
from globee.install import FAIRIES, OWNER, bot_agents, install
from tests.fake_agent import FakeAgent


class FakeDesk:
    def __init__(self, prompt):
        self.shown, self.answers = prompt, []
        self.runner = SimpleNamespace(agents={a.name: a for a in AGENTS})

    def prompt(self, prompt_id):
        return self.shown

    def answer(self, *args):
        self.answers.append(args)
        return "💌 답 받았어요!"

    def pending(self):
        return []


class Replies:
    def __init__(self):
        self.sent, self.modals, self.defers = [], [], 0

    async def send_message(self, text, **more):
        self.sent.append(text)

    async def send(self, text, **more):
        self.sent.append(text)

    async def send_modal(self, modal):
        self.modals.append(modal)

    async def defer(self, **more):
        self.defers += 1

    def is_done(self):
        return self.defers > 0


def click(custom_id, user=7, guild=1, channel=2, **data):
    replies = Replies()
    return SimpleNamespace(
        data={"custom_id": custom_id, **data},
        user=SimpleNamespace(id=user),
        guild_id=guild,
        channel_id=channel,
        response=replies,
        followup=replies,
        message=None,
    )


@pytest.fixture(autouse=True)
def no_forge_key(monkeypatch):
    monkeypatch.delenv("FORGE_ENCRYPTION_KEY", raising=False)


@pytest.fixture
def prompt():
    return Prompt(
        uuid4(),
        "제목",
        ["줄"],
        [{"label": "적기", "form": True}, {"label": "그만", "answer": "stop"}],
        {"note": "계획"},
        ["대파", "계란"],
    )


def send(prompt, *clicks):
    async def go():
        desk = FakeDesk(prompt)
        bot = Bot(desk, 1, 2, 7)
        for one in clicks:
            await bot.on_interaction(one)
        return desk

    return asyncio.run(go())


@pytest.mark.parametrize("who", [{"user": 8}, {"guild": 9}, {"channel": 9}])
def test_t5b_stranger_cannot_answer(prompt, who):
    one = click(f"globee:b:{prompt.id}:1", **who)
    assert send(prompt, one).answers == []
    assert one.response.sent == ["🔐 이 카드에 답할 권한이 없어요"]


def test_button_modal_and_picks(prompt):
    form = click(f"globee:b:{prompt.id}:0")
    desk = send(
        prompt,
        form,
        click(f"globee:b:{prompt.id}:1"),
        click(f"globee:p:{prompt.id}:0", values=["1", "99", "x"]),
        click(
            f"globee:m:{prompt.id}:0",
            components=[{"components": [{"custom_id": "note", "value": "피크닉"}]}],
        ),
        click("someone-else:1"),
    )
    assert len(form.response.modals) == 1
    assert [a[1:] for a in desk.answers] == [
        (1, "discord:7", {}, []),
        (None, "discord:7", {}, ["계란"]),
        (0, "discord:7", {"note": "피크닉"}, []),
    ]


def upload(user=7, size=10, broken=False):
    """/영수증에 사진을 붙인 것처럼 부른다. (답, 내려받을 때의 defer 횟수, 접수한 것)"""
    one = click("", user=user)
    seen, submitted = [], []

    async def read():
        seen.append(one.response.defers)
        if broken:
            raise OSError("사진 주소")
        return b"image"

    async def go():
        desk = FakeDesk(None)
        desk.submit = lambda *args: submitted.append(args) or "받았어요"
        bot = Bot(desk, 1, 2, 7)
        photo = SimpleNamespace(size=size, read=read, content_type="image/png")
        await bot.tree.get_command("영수증").callback(one, photo, None)

    asyncio.run(go())
    return one.response, seen, submitted


def test_receipt_defers_once_before_download():
    replies, seen, submitted = upload()
    assert seen == [1] and replies.defers == 1
    assert len(submitted) == 1 and replies.sent == ["받았어요"]


def test_receipt_download_error_is_told():
    replies, _, submitted = upload(broken=True)
    assert submitted == []
    assert replies.sent == ["🖼️ 사진을 읽지 못했어요. 다시 올려 주세요"]


@pytest.mark.parametrize("who", [{"user": 8}, {"size": 9 * 1024 * 1024}])
def test_receipt_refused_without_download(who):
    replies, seen, submitted = upload(**who)
    assert seen == [] and submitted == [] and replies.defers == 0
    assert len(replies.sent) == 1


def test_answer_error_keeps_buttons_and_post_error_stays_inside(prompt, caplog):
    edits = []

    async def edit(**more):
        edits.append(more)

    def fail(*args):
        raise RuntimeError("비밀 내용")

    async def go():
        desk = FakeDesk(prompt)
        desk.answer = desk.pending = fail
        one = click(f"globee:b:{prompt.id}:1")
        one.message = SimpleNamespace(edit=edit)
        await Bot(desk, 1, 2, 7).on_interaction(one)
        return one.response.sent

    [said] = asyncio.run(go())
    assert "확인하지 못했어요" in said and edits == []
    assert "RuntimeError" in caplog.text and "비밀 내용" not in caplog.text + said


def test_view_modal_and_text_fit_discord_limits(prompt):
    async def go():
        prompt.lines = ["가" * 3000]
        prompt.picks = [str(n) for n in range(40)]
        view = make_view(prompt)
        assert len(view.children) == 3 and view.is_persistent()
        assert len(make_modal(prompt, 0).children) == 1
        assert len(make_text(prompt)) <= 2000

    asyncio.run(go())


def test_read_fields_new_label_shape():
    data = {"components": [{"component": {"custom_id": "a", "value": "1"}}]}
    assert read_fields(data) == {"a": "1"}


def test_commands_are_registered(prompt):
    async def go():
        return {c.name for c in Bot(FakeDesk(prompt), 1, 2, 7).tree.get_commands()}

    names = {"정리", "일정", "저녁", "영수증", "재고", "현황", "쓰기", "기록"}
    names |= {"매물", "일기", "시세", "루틴추천"}
    assert asyncio.run(go()) == names


def test_command_choices_come_from_agents(prompt):
    async def go():
        tree = Bot(FakeDesk(prompt), 1, 2, 7).tree
        return {
            name: {c.value for c in tree.get_command(name).parameters[0].choices}
            for name in ("현황", "쓰기", "기록")
        }

    assert asyncio.run(go()) == {
        "현황": {"calendar", "organizer", "fridge", "workout", "translator"},
        "쓰기": {"calendar", "fridge", "dog", "forge"},
        "기록": {
            "calendar",
            "organizer",
            "fridge",
            "dog",
            "forge",
            "workout",
            "translator",
        },
    }


@pytest.mark.parametrize("who", [7, 8])
def test_write_modal_is_only_for_approver(who):
    written = []
    one = click(
        "globee:w:dog",
        user=who,
        components=[{"components": [{"custom_id": "text", "value": "매물 글"}]}],
    )

    async def go():
        desk = FakeDesk(None)
        desk.write = lambda *args: written.append(args) or "받았어요"
        await Bot(desk, 1, 2, 7).on_interaction(one)

    asyncio.run(go())
    assert written == ([("dog", "매물 글", {})] if who == 7 else [])
    assert len(one.response.sent) == 1


def test_lost_reply_still_removes_buttons_and_posts(prompt, caplog):
    edits, posted = [], []

    async def edit(**more):
        edits.append(more)

    async def lost(*args, **more):
        raise OSError("비밀 내용")

    async def go():
        desk = FakeDesk(prompt)
        desk.pending = lambda: posted.append(1) or []
        one = click(f"globee:b:{prompt.id}:1")
        one.message = SimpleNamespace(edit=edit)
        one.followup = SimpleNamespace(send=lost)
        await Bot(desk, 1, 2, 7).on_interaction(one)
        return desk

    assert len(asyncio.run(go()).answers) == 1
    assert edits == [{"view": None}] and posted == [1]
    assert "OSError" in caplog.text and "비밀 내용" not in caplog.text


@pytest.fixture(autouse=True)
def no_google_login(monkeypatch):
    """이 노트북에 구글 로그인이 있어도 결과가 같게 한다."""
    monkeypatch.setattr("globee.install.logged_in", lambda: False)


def test_install_twice_makes_one(session):
    from contextlib import nullcontext

    def db():
        return nullcontext(session)

    assert install(db) == install(db)
    assert installed(session) == sorted([*FAIRIES, "dog", "workout"])


def installed(session):
    return sorted(row.agent for row in session.query(AgentInstallation))


def test_forge_is_installed_only_with_its_key(session, monkeypatch):
    monkeypatch.setenv("FORGE_ENCRYPTION_KEY", "key")
    install(lambda: nullcontext(session))
    assert "forge" in installed(session)


@pytest.mark.parametrize(
    ("token", "expected"),
    [("abc", FAIRIES), ("", ()), (None, ()), ("your-bot-token", ())],
)
def test_bot_agents_only_when_set_up(monkeypatch, token, expected):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    if token is not None:
        monkeypatch.setenv("DISCORD_BOT_TOKEN", token)
    assert bot_agents() == expected


NIGHT = datetime(2027, 1, 1, 23, 30, tzinfo=ZoneInfo("Asia/Seoul"))
NOON = NIGHT.replace(hour=12)


def webhook(world, bots):
    sent: list[str] = []
    world.runner.send = lambda agent, text: sent.append(text)
    world.runner.bot_agents = bots
    world.runner.bot_owner = "user-1"
    if bots:
        world.desk.beat()
    return sent


def approve_dinner(world, sent, now):
    world.desk.submit("fridge", {"cook": True})
    card = world.card()
    world.runner.send_notifications(now)  # 승인 요청
    world.press(card, "안 들러요")
    world.session.flush()
    world.runner.send_notifications(now)  # 결과
    world.session.flush()
    return sent


def test_webhook_skips_what_the_bot_shows(world):
    sent = webhook(world, FAIRIES)
    assert approve_dinner(world, sent, NIGHT) == []  # 방해 금지여도 바로 지운다
    assert world.session.query(Outbox).count() == 0


def test_silent_bot_falls_back_to_webhook(world, monkeypatch):
    sent = webhook(world, FAIRIES)
    monkeypatch.setattr(store, "BOT_SILENCE", timedelta())
    world.desk.submit("fridge", {"cook": True})
    world.card()
    world.runner.send_notifications(NOON)
    [text] = sent
    assert "이대로 해도 될까요" in text and text.endswith(
        "(😴 봇이 꺼져 있어 여기로 알려요)"
    )


def test_card_is_held_at_night_unless_asked(world):
    world.desk.submit("fridge", {"cook": True})
    assert world.desk.pending(NIGHT.time()) == []
    assert world.desk.pending(NOON.time()) == world.desk.pending()
    assert world.desk.pending() != []


def test_result_edits_the_card_even_at_night(world):
    world.desk.submit("fridge", {"cook": True})
    card = world.card()
    world.desk.mark_posted(card.id, 555)
    world.press(card, "오늘은 요리 안 할래요")
    [result] = world.desk.pending(NIGHT.time())
    assert result.message == 555 and result.title == card.title
    assert result.lines[0] == "🙅 하지 않았어요. 아무것도 바뀌지 않았어요"
    assert not any(line.startswith("▶") for line in result.lines)


@pytest.mark.parametrize("gone", [False, True])
def test_bot_edits_or_posts_again(prompt, gone):
    prompt.message = 555
    edits, sends, posted = [], [], []

    async def edit(**more):
        if gone:
            response = SimpleNamespace(status=404, reason="Not Found")
            raise discord.NotFound(response, "gone")
        edits.append(more["view"])

    async def send(text, **more):
        sends.append(text)
        return SimpleNamespace(id=777)

    channel = SimpleNamespace(
        send=send, get_partial_message=lambda i: SimpleNamespace(edit=edit)
    )

    async def go():
        desk = FakeDesk(prompt)
        desk.pending = lambda: [prompt]
        desk.mark_posted = lambda *args: posted.append(args)
        bot = Bot(desk, 1, 2, 7)
        bot.get_partial_messageable = lambda *a, **k: channel
        await bot.post_now()

    asyncio.run(go())
    assert (len(edits), len(sends)) == ((0, 1) if gone else (1, 0))
    assert posted == [(prompt.id, 777 if gone else 555, 2)]


def test_webhook_sends_all_without_bot(world):
    sent = approve_dinner(world, webhook(world, ()), NOON)
    # 마지막은 이어지는 레시피 카드의 승인 요청이다
    assert [("이대로 해도 될까요" in text) for text in sent] == [True, False, True]


def test_failure_before_the_card_goes_to_webhook(world):
    sent = webhook(world, FAIRIES)
    world.llm.answers["Receipt"] = RejectedError
    world.desk.submit("fridge", {"text": "계란"})
    world.session.flush()
    world.runner.send_notifications(NOON)
    assert sent == ["[냉장고 요정] 🥲 하지 못했어요. 아무것도 바뀌지 않았어요"]


@pytest.mark.parametrize("name", FAIRIES)
def test_fairy_quiet_hours_can_be_changed(world, name):
    row = world.session.get(AgentInstallation, world.ids[name])
    row.config = {}  # 전에 저장한 설정에는 quiet_hours가 없다
    world.runner.configure(row.id, {"quiet_hours": "01:00-02:00"})
    assert row.config == {"quiet_hours": "01:00-02:00"}


def turn(world, enabled):
    world.runner.configure(world.ids["fridge"], {}, enabled)


@pytest.mark.parametrize("bots", [(), FAIRIES])
def test_turned_off_fairy_expiry_goes_to_webhook(world, bots):
    sent = webhook(world, bots)
    world.desk.submit("fridge", {"cook": True})
    world.card()
    turn(world, False)
    world.runner.send_notifications(NOON)  # 승인할 수 없는 요청은 보내지 않는다
    assert sent == []
    assert len(world.runner.expire_approvals()) == 1
    world.session.flush()
    world.runner.send_notifications(NOON)
    assert sent == ["[냉장고 요정] ⌛ 하루가 지나서 닫았어요. 아무것도 바뀌지 않았어요"]


def test_turned_off_card_is_not_posted(world):
    world.desk.submit("fridge", {"cook": True})
    world.desk.pending()  # 카드를 만들었지만 아직 올리지 않았다
    turn(world, False)
    assert world.cards() == []
    world.runner.expire_approvals()
    world.session.flush()
    turn(world, True)
    assert [p for p in world.cards() if p.buttons] == []


def test_saved_result_is_posted_even_if_turned_off(world):
    world.desk.submit("fridge", {"cook": True})
    card = world.card()
    world.press(card, "오늘은 요리 안 할래요")
    world.desk.pending()  # 결과를 적었지만 아직 올리지 않았다
    turn(world, False)
    assert [p.lines for p in world.cards()] == [
        ["🙅 하지 않았어요. 아무것도 바뀌지 않았어요"]
    ]


# 글로브 ID는 무작위라, 새로 만든 글로브가 원래 것보다 앞설 수 있다
FIRST_ID = UUID(int=1)


def test_install_keeps_the_globe_with_fairies(session):
    def db():
        return nullcontext(session)

    mine = install(db)
    session.add(Workspace(id=FIRST_ID, owner_user_id=OWNER, name="새 글로브"))
    session.flush()
    assert install(db) == mine
    assert len(installed(session)) == len(FAIRIES) + 2  # 탐지견과 핏 글로비


def test_fairy_in_another_globe_goes_to_webhook(world):
    sent = webhook(world, FAIRIES)
    world.session.add(Workspace(id=FIRST_ID, owner_user_id="user-1", name="새 글로브"))
    world.session.flush()
    other = AgentInstallation(workspace_id=FIRST_ID, agent="fridge")
    world.session.add(other)
    world.session.flush()
    world.runner.submit(other.id, {"cook": True})
    world.runner.send_notifications(NOON)
    assert sent == ["[냉장고 요정] 🕯️ 이대로 해도 될까요? 하루 동안 기다릴게요"]


def add_fake(world, workspace_id):
    """세 요정이 아닌 에이전트를 등록하고 설치한다."""
    world.runner.agents["fake"] = FakeAgent()
    row = AgentInstallation(workspace_id=workspace_id, agent="fake")
    world.session.add(row)
    world.session.flush()
    return row.id


def test_any_agent_in_the_bot_globe_is_shown_once(world):
    sent = webhook(world, FAIRIES)
    add_fake(world, world.globe)
    world.desk.write("fake", "메모")  # write_payload가 없으면 받지 않는다
    assert world.cards() == []
    world.runner.agents["fake"].write_payload = {}
    world.desk.write("fake", "메모")
    card = world.card()
    world.runner.send_notifications(NOON)  # 승인 요청은 봇이 올렸다
    world.press(card, card.buttons[0]["label"])
    world.session.flush()
    world.runner.send_notifications(NOON)
    assert sent == []
    assert [p.lines for p in world.cards()] == [["✨ 다 했어요!"]]


def test_any_agent_in_another_globe_goes_to_webhook(world):
    sent = webhook(world, FAIRIES)
    world.session.add(Workspace(id=FIRST_ID, owner_user_id="user-1", name="새 글로브"))
    world.session.flush()
    other = add_fake(world, FIRST_ID)
    world.runner.submit(other, {"text": "메모"})
    assert world.cards() == []
    world.runner.send_notifications(NOON)
    assert sent == ["[연습용] 🕯️ 이대로 해도 될까요? 하루 동안 기다릴게요"]


def test_records_and_empty_overview(world):
    add_fake(world, world.globe)
    assert world.desk.records() == ["📭 아직 기록이 없어요"]
    assert world.desk.overview("fake") == ["🫧 지금은 보여 줄 것이 없어요"]
    record = Record("1", "제목", "요약", "끝", NOON)
    world.runner.agents["fake"].records = lambda ctx: [record]
    assert world.desk.records("fake") == ["[끝] 제목 — 요약"]


# ---------- 말로 시키기 ----------


def said_in_channel(
    text="저녁 뭐 먹지", user=7, channel=2, bot=False, webhook=None, files=()
):
    replies = []

    async def reply(said, **more):
        replies.append(said)

    return SimpleNamespace(
        content=text,
        channel=SimpleNamespace(id=channel),
        author=SimpleNamespace(id=user, bot=bot),
        webhook_id=webhook,
        type=discord.MessageType.default,
        attachments=[SimpleNamespace(filename=name) for name in files],
        reply=reply,
        replies=replies,
    )


def chat(message, answer="맡겼어요"):
    asked = []

    def work(text):
        asked.append(text)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def go():
        desk = FakeDesk(None)
        desk.chat = work
        await Bot(desk, 1, 2, 7).on_message(message)

    asyncio.run(go())
    return asked, message.replies


@pytest.mark.parametrize(
    "other",
    [
        {"user": 8},
        {"channel": 9},
        {"bot": True},
        {"webhook": 3},
        {"text": "  "},
        {"text": "", "files": ("photo.png",)},
        {"text": "/저녁"},
    ],
)
def test_chat_ignores_others_without_asking_llm(other):
    assert chat(said_in_channel(**other)) == ([], [])


@pytest.mark.parametrize(
    "long", [{"text": "가" * 4001}, {"text": "", "files": ("message.txt",)}]
)
def test_chat_too_long_goes_to_write(long):
    assert chat(said_in_channel(**long)) == ([], [words.TOO_LONG])


def test_chat_replies_only_when_there_is_something_to_say(caplog):
    assert chat(said_in_channel()) == (["저녁 뭐 먹지"], ["맡겼어요"])
    assert chat(said_in_channel(), answer=None) == (["저녁 뭐 먹지"], [])
    _, replies = chat(said_in_channel("비밀 내용"), answer=OSError("비밀 내용"))
    assert replies == ["⏳ 지금은 할 수 없어요. 잠시 뒤 다시 해 주세요"]
    assert "OSError" in caplog.text and "비밀 내용" not in caplog.text


def test_missing_intent_starts_again_without_chat(monkeypatch):
    runs = []

    def run(bot, token, **more):
        runs.append(bot.intents.message_content)
        if bot.intents.message_content:
            raise discord.PrivilegedIntentsRequired(None)

    monkeypatch.setattr(Bot, "run", run)
    app.run_bot(FakeDesk(None), "token", 1, 2, 7)
    assert runs == [True, False]


def picks(world, job, several=False):
    world.desk.llm = lambda: world.llm
    world.llm.answers["Pick"] = {"job": job, "several": several}


def number_of(world, what):
    jobs = [
        job
        for name in world.desk.installations()
        for job in getattr(world.runner.agents[name], "chat_jobs", {})
    ]
    return jobs.index(what) + 1


def submitted(world, monkeypatch):
    found = []
    real = world.runner.submit

    def submit(installation, payload):
        found.append(payload)
        return real(installation, payload)

    monkeypatch.setattr(world.runner, "submit", submit)
    return found


@pytest.mark.parametrize(
    ("what", "payload"),
    [
        ("날짜가 있는 약속을 일정에 넣기", {"kind": "text", "text": "적은 말"}),
        ("장 봐 온 것(영수증 글) 적기", {"text": "적은 말"}),
        ("저녁 메뉴 정하기", {"cook": True}),
    ],
)
def test_chat_submits_what_the_agent_declared(world, monkeypatch, what, payload):
    found = submitted(world, monkeypatch)
    # 접수한 뒤의 실행이 읽을 답. 카드까지 올라가야 성공 문구가 나온다
    tomorrow = (
        (datetime.now(ZoneInfo("Asia/Seoul")) + timedelta(days=1)).date().isoformat()
    )
    world.llm.answers |= {
        "TextEvent": {
            "is_event": True,
            "title": "점심 약속",
            "date": tomorrow,
            "start_time": "12:00",
            "minutes": 60,
        },
        "Receipt": {
            "items": [
                {
                    "name": "계란",
                    "kind": "ingredient",
                    "category": "기타",
                    "tracking": "count",
                    "quantity": 1,
                    "unit": "개",
                }
            ]
        },
    }
    picks(world, number_of(world, what))
    said = world.desk.chat("적은 말")
    assert found == [payload]
    assert words.ACCEPTED in said


def test_chat_does_nothing_when_unsure_or_two_jobs(world, monkeypatch):
    found = submitted(world, monkeypatch)
    picks(world, 0)
    assert world.desk.chat("오늘 날씨 좋다") is None
    picks(world, 1, several=True)
    assert world.desk.chat("일정 넣고 저녁도") == "☝️ 한 번에 하나만 말해 주세요"
    picks(world, 99)
    with pytest.raises(RejectedError):
        world.desk.chat("아무 말")
    assert found == []


def test_turned_off_agent_is_not_offered(world):
    turn(world, False)
    asked = []

    def extract(instructions, text, schema, **more):
        asked.append(instructions)
        return schema(job=0, several=False)

    world.desk.llm = lambda: SimpleNamespace(extract=extract)
    world.desk.chat("저녁")
    assert "일정에 넣기" in asked[0] and "저녁 메뉴" not in asked[0]


def test_chat_takes_a_listing(session):
    def db():
        return nullcontext(session)

    globe = Workspace(owner_user_id="user-1", name="집")
    session.add(globe)
    session.flush()
    session.add(AgentInstallation(workspace_id=globe.id, agent="dog"))
    session.flush()
    llm = SimpleNamespace(
        extract=lambda i, text, schema, **more: schema(job=1, several=False)
    )
    desk = Desk(Runner([DogAgent(db=db)], db=db), globe.id, db=db, llm=lambda: llm)
    said = desk.chat("망원동 12-3 전세 2억")
    # 탐지견은 접수하면 바로 검사한다. 여기는 LLM 키가 없어 검사가 실패할 수 있다
    assert said.startswith((words.ACCEPTED, words.ACCEPTED_FAILED))
    assert session.query(DogListing).count() == 1


def test_two_posts_at_once_send_a_card_once(prompt):
    """10초 반복과 명령 뒤의 올리기가 겹쳐도 카드는 한 번만 올라간다."""
    sent, posted = [], []

    async def send(text, **more):
        await asyncio.sleep(0.01)
        sent.append(text)

    async def go():
        desk = FakeDesk(prompt)
        desk.pending = lambda: [] if posted else [prompt]
        desk.mark_posted = lambda prompt_id, *args: posted.append(prompt_id)
        bot = Bot(desk, 1, 2, 7)
        bot.get_partial_messageable = lambda *a, **k: SimpleNamespace(send=send)
        await asyncio.wait_for(asyncio.gather(bot.post_now(), bot.post_now()), 5)

    asyncio.run(go())
    assert len(sent) == 1 and posted == [prompt.id]


@pytest.mark.parametrize("name", ["매물", "일기"])
@pytest.mark.parametrize("who", [7, 8])
def test_direct_command_opens_the_modal_only_for_approver(name, who):
    one = click("", user=who)

    async def go():
        bot = Bot(FakeDesk(None), 1, 2, 7)
        await bot.tree.get_command(name).callback(one)

    asyncio.run(go())
    if who != 7:
        assert one.response.modals == []
        return
    [modal] = one.response.modals
    fields = [item.custom_id for item in modal.children]
    assert fields == (["text", "visit_at"] if name == "매물" else ["text"])


@pytest.mark.parametrize(
    ("value", "found"),
    [
        ("7", {7}),
        ("7, 8,9", {7, 8, 9}),
        ("", set()),
        ("7,", set()),
        ("7,,8", set()),
        ("7,abc", set()),
        ("000000000000000000", set()),
    ],
)
def test_approver_ids(value, found):
    assert app.read_ids(value) == found


@pytest.mark.parametrize(("user", "allowed"), [(7, True), (8, True), (9, False)])
def test_only_listed_people_can_answer_and_chat(prompt, user, allowed):
    one = click(f"globee:b:{prompt.id}:1", user=user)
    message = said_in_channel(user=user)

    async def go():
        desk = FakeDesk(prompt)
        desk.chat = lambda text: "맡겼어요"
        bot = Bot(desk, 1, 2, frozenset({7, 8}))
        await bot.on_interaction(one)
        await bot.on_message(message)
        return desk

    desk = asyncio.run(go())
    # 승인 기록에는 누른 사람의 ID가 그대로 남는다
    assert [args[2] for args in desk.answers] == (
        [f"discord:{user}"] if allowed else []
    )
    assert message.replies == (["맡겼어요"] if allowed else [])


def test_heartbeat_goes_on_while_posting_is_stuck(prompt):
    beats, stuck = [], threading.Event()

    async def nothing(*args, **more):
        return None

    async def go():
        desk = FakeDesk(prompt)
        desk.beat = lambda: beats.append(1)
        desk.pending = lambda *args: stuck.wait(5) and []
        bot = Bot(desk, 1, 2, 7)
        bot.wait_until_ready = bot.tree.sync = nothing
        bot.is_ready = lambda: True
        bot.heartbeat.change_interval(seconds=0.01)
        await bot.setup_hook()
        for _ in range(200):
            if len(beats) >= 3:
                break
            await asyncio.sleep(0.01)
        seen = len(beats)
        stuck.set()
        bot.post_cards.cancel()
        bot.heartbeat.cancel()
        return seen

    assert asyncio.run(go()) >= 3


def test_heartbeat_only_while_connected(prompt):
    beats = []

    async def go():
        desk = FakeDesk(prompt)
        desk.beat = lambda: beats.append(1)
        bot = Bot(desk, 1, 2, 7)
        await bot.heartbeat()  # 아직 접속 전
        bot.is_ready = lambda: True
        await bot.on_disconnect()
        await bot.heartbeat()
        await bot.on_resumed()
        bot.is_closed = lambda: True
        await bot.heartbeat()
        assert beats == []
        bot.is_closed = lambda: False
        await bot.heartbeat()

    asyncio.run(go())
    assert beats == [1]


FRIDGE = 33


@pytest.mark.parametrize(("channel", "heard"), [(2, True), (FRIDGE, True), (9, False)])
def test_every_configured_channel_is_heard(channel, heard):
    async def main():
        bot = Bot(FakeDesk(None), 1, 2, 7, channels={"fridge": FRIDGE})
        assert bot.allowed(click("x", channel=channel)) is heard
        assert bot.listens(channel) is heard

    asyncio.run(main())


def test_card_goes_to_the_agent_channel_and_is_edited_where_it_was_posted():
    used = []

    def channel(channel_id, **kwargs):
        async def send(*args, **kwargs):
            used.append(("send", channel_id))
            return SimpleNamespace(id=100)

        async def edit(**kwargs):
            used.append(("edit", channel_id))

        return SimpleNamespace(
            send=send,
            get_partial_message=lambda message: SimpleNamespace(edit=edit),
        )

    async def main():
        bot = Bot(FakeDesk(None), 1, 2, 7, channels={"fridge": FRIDGE})
        bot.get_partial_messageable = channel
        new = Prompt(uuid4(), "제목", [], agent="fridge")
        assert await bot.put(new) == (100, FRIDGE)
        assert await bot.put(Prompt(uuid4(), "제목", [], agent="dog")) == (100, 2)
        moved = Prompt(uuid4(), "제목", [], message=5, agent="fridge", channel=44)
        assert await bot.put(moved) == (5, 44)
        old = Prompt(uuid4(), "제목", [], message=5, agent="fridge")
        assert await bot.put(old) == (5, 2)  # 채널을 적기 전의 글은 공용 채널에 있다
        assert bot.allowed(click("x", channel=44), posted=44)

    asyncio.run(main())
    assert used == [("send", FRIDGE), ("send", 2), ("edit", 44), ("edit", 2)]


def test_posted_channel_follows_the_result(world):
    world.desk.submit("fridge", {"cook": True})
    cards = world.desk.pending()
    assert [c.agent for c in cards] == ["fridge"]
    world.desk.mark_posted(cards[0].id, 555, FRIDGE)
    world.press(cards[0], cards[0].buttons[-1]["label"])
    [result] = world.desk.pending()
    assert (result.message, result.channel) == (555, FRIDGE)
