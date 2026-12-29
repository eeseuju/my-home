"""진짜 탐지견을 봇의 창구(Desk)와 함께 돌린다. 외부 서비스는 test_dog.py의 가짜."""

from contextlib import nullcontext
from datetime import datetime

import pytest

from globee.agents.dog import DogAgent
from globee.bot.desk import Desk
from globee.core import store
from globee.core.models import AgentInstallation, Workspace
from globee.core.outbox import SEOUL
from globee.install import FAIRIES
from tests.agents.dog.test_dog import (  # noqa: F401  fixture를 함께 쓴다
    INFO,
    calendar,
    installation,
    openai,
    runner,
    todo,
)

NOON = datetime(2027, 1, 1, 12, 0, tzinfo=SEOUL)
TEXT = "OO동 123-4 햇살빌라 3층 투룸, 전용 49㎡"  # 보증금이 없어 묻게 된다


@pytest.fixture
def bot(session, runner, installation):  # noqa: F811
    """(창구, 웹훅으로 간 글, 정기 실행 한 번과 봇이 올리는 한 번)."""
    globe = session.get(AgentInstallation, installation).workspace_id
    # 봇 글로브는 install.py가 세 요정을 설치한 곳이다
    session.add(AgentInstallation(workspace_id=globe, agent="fridge"))
    session.flush()
    sent: list[str] = []
    runner.send = lambda agent, text: sent.append(text)
    runner.bot_agents = FAIRIES
    runner.bot_owner = session.get(Workspace, globe).owner_user_id
    desk = Desk(runner, globe, db=lambda: nullcontext(session))

    def turn():
        """정기 실행 한 번과 봇이 올리는 한 번."""
        runner.run_scheduled("dog")
        desk.beat()
        session.flush()
        runner.send_notifications(NOON)
        session.flush()
        found = desk.pending()
        for prompt in found:
            desk.mark_posted(prompt.id)
        return found

    return desk, sent, turn


def test_write_ask_answer_approve_and_record(
    session,
    bot,
    runner,  # noqa: F811
    calendar,  # noqa: F811
    openai,  # noqa: F811
    installation,  # noqa: F811
):
    desk, sent, turn = bot
    openai.answer = {**INFO, "building_name": None, "deposit_manwon": None}
    desk.write("dog", TEXT)
    [asked] = turn()
    assert "보증금" in asked.title and "123-4" not in asked.title
    assert [b["label"] for b in asked.buttons] == ["직접 적기"]
    # 질문이 있다는 것은 웹훅이 한 번 알린다. 질문 자체는 봇만 올린다
    assert sent == ["[전세사기탐지] 🙋 알려 주실 것이 있어요. 질문에 답해 주세요."]

    wrong = desk.answer(asked.id, 0, "discord:1", fields={"answer": "몰루"})
    assert wrong.startswith("⚠️")
    said = desk.answer(asked.id, 0, "discord:1", fields={"answer": "2억 9천"})
    assert said == "💌 답 받았어요!"
    [card] = turn()
    assert card.title.startswith("🔴")
    shown = "\n".join([card.title, *card.lines])
    assert "주소 OO동 · 보증금" in shown and "123-4" not in shown
    # 웹이 보는 승인 카드에는 번지가 그대로 있다
    [run_id] = store.waiting_runs(session, installation)
    assert "OO동 123-4" in runner.card(run_id)["summary"][0]
    assert desk.answer(card.id, 0, "discord:1").startswith("✨")
    session.flush()
    [result] = turn()
    assert result.lines == ["✨ 다 했어요!"]
    assert "123-4" not in result.title
    assert turn() == []
    assert len(sent) == 1 and len(calendar.events) == 1

    shown = "\n".join(desk.records("dog"))
    assert "OO동" in shown and "29,000" in shown
    for private in ("123-4", "햇살", "투룸"):
        assert private not in shown
    assert desk.overview("dog") == ["🫧 지금은 보여 줄 것이 없어요"]


def test_area_candidates_can_also_be_typed(bot, openai):  # noqa: F811
    desk, _, turn = bot
    openai.answer = {**INFO, "building_name": None, "area_m2": None}
    desk.write("dog", "OO동 123-4 빌라 49㎡, 전세 2억 9천")
    [asked] = turn()
    assert [b["label"] for b in asked.buttons] == ["49㎡", "모르겠어요", "직접 적기"]
    assert asked.buttons[2]["form"] and list(asked.fields) == ["answer"]

    assert desk.answer(asked.id, 2, "discord:1", fields={"answer": "15평"}) == (
        "💌 답 받았어요!"
    )
    [card] = turn()
    assert "49.59㎡(직접 입력)" in card.lines[0]


def test_unknown_address_on_the_card(bot, openai):  # noqa: F811
    desk, _, turn = bot
    openai.answer = {**INFO, "building_name": None, "address": None}
    desk.write("dog", "빌라 전용 49㎡, 전세 2억 9천")
    [asked] = turn()
    desk.answer(asked.id, 0, "discord:1", fields={"answer": "모름"})
    [card] = turn()
    assert "주소 미확인" in card.title
    assert card.lines[0].startswith("읽은 값: 주소 모름 · 보증금")


@pytest.mark.parametrize(
    ("address", "mark", "shown"),
    [
        ("OO동 123-4", "", "OO동"),
        ("OO동 산 12", "(직접 입력)", "OO동"),
        ("서울 OO구 OO로12길 5", "", "서울 OO구 OO로12길"),
        ("123-4 OO동", "", "OO동"),
        ("모름", "", "모름"),
    ],
)
def test_chat_card_drops_the_lot_number(address, mark, shown):
    line = f"읽은 값: 주소 {address}{mark} · 보증금 29,000만 원"
    card = {"title": "제목", "summary": [line, "근거"], "planned": []}
    assert DogAgent().chat_card(card)["summary"] == [
        f"읽은 값: 주소 {shown}{mark} · 보증금 29,000만 원",
        "근거",
    ]
    assert card["summary"][0] == line  # 받은 카드는 바꾸지 않는다
