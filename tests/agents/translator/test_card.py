from types import SimpleNamespace
from uuid import uuid4

from globee.bot.desk import Desk
from globee.core.models import BotPrompt


def shown(chat_lines):
    agent = SimpleNamespace(chat_lines=chat_lines)
    desk = Desk(SimpleNamespace(agents={"translator": agent}), uuid4(), None, None)
    row = BotPrompt(
        id=uuid4(), payload={"title": "새 의뢰", "lines": ["첨부 1개"], "question": "q"}
    )
    return desk._shown(row, "translator").lines, row.payload["lines"]


def test_details_are_added_but_not_stored():
    assert shown(lambda question: [f"누가 {question}"]) == (
        ["누가 q", "첨부 1개"],
        ["첨부 1개"],
    )


def test_card_is_posted_even_if_details_fail():
    assert shown(lambda question: 1 / 0) == (["첨부 1개"], ["첨부 1개"])
