"""봇이 누른 사람과 장소를 확인하는지. Discord에는 접속하지 않는다."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from globee.bot import Bot, make_modal, make_text, make_view, read_fields
from globee.desk import Prompt
from globee.install import FAIRIES, install


class FakeDesk:
    def __init__(self, prompt):
        self.shown, self.answers, self.submitted = prompt, [], []

    def prompt(self, prompt_id):
        return self.shown

    def answer(self, *args):
        self.answers.append(args)
        return "답을 받았어요"

    def submit(self, agent, payload):
        self.submitted.append((agent, payload))
        return "접수했어요"

    def pending(self):
        return []


class Replies:
    def __init__(self):
        self.sent, self.modals = [], []

    async def send_message(self, text, **more):
        self.sent.append(text)

    async def send(self, text, **more):
        self.sent.append(text)

    async def send_modal(self, modal):
        self.modals.append(modal)

    async def defer(self, **more):
        pass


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
    assert one.response.sent == ["이 카드에 답할 권한이 없어요"]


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

    assert asyncio.run(go()) == {
        "정리",
        "일정",
        "저녁",
        "영수증",
        "재고",
        "현황",
        "쓰기",
        "기록",
        "보기",
    }


def test_write_modal_submits_text_without_chat_message(prompt):
    modal_submit = click(
        "globee:w:forge",
        components=[{"components": [{"custom_id": "text", "value": "오늘 너무 피곤했어"}]}],
    )
    desk = send(prompt, modal_submit)
    assert desk.submitted == [("forge", {"text": "오늘 너무 피곤했어"})]
    assert modal_submit.followup.sent == ["접수했어요"]


def test_write_modal_refuses_stranger(prompt):
    modal_submit = click(
        "globee:w:forge",
        user=999,
        components=[{"components": [{"custom_id": "text", "value": "비밀"}]}],
    )
    desk = send(prompt, modal_submit)
    assert desk.submitted == []
    assert modal_submit.response.sent == ["이 명령을 쓸 권한이 없어요"]


def test_desk_result_has_skipped_message():
    from globee.core.states import RunStatus
    from globee.desk import RESULT

    assert RunStatus.SKIPPED in RESULT


def test_desk_post_results_switch_defaults_true():
    from globee.desk import Desk

    desk = Desk(None, uuid4())  # type: ignore[arg-type]
    assert desk.post_results is True
    quiet = Desk(None, uuid4(), post_results=False)  # type: ignore[arg-type]
    assert quiet.post_results is False


def test_install_twice_makes_one(session):
    from contextlib import nullcontext

    from globee.core.models import AgentInstallation

    def db():
        return nullcontext(session)

    assert install(db) == install(db)
    assert session.query(AgentInstallation).count() == len(FAIRIES)
