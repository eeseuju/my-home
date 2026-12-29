"""카드가 올라오지 않을 요청이면 기다리게 하지 않고 이유를 바로 알린다."""

from datetime import datetime, timedelta

import pytest

from globee.agents.calendar.schema import SEOUL
from globee.core import words
from tests.fairies_world import World


def send(world, text, days=3, is_event=True):
    day = datetime.now(SEOUL).date() + timedelta(days)
    world.llm.answers["TextEvent"] = {
        "is_event": is_event,
        "title": "약속",
        "date": str(day) if is_event else None,
        "start_time": "19:00" if is_event else None,
        "minutes": 60,
    }
    return world.desk.submit("calendar", {"kind": "text", "text": text})


@pytest.mark.parametrize(
    ("days", "is_event", "said"),
    [(3, False, "날짜를 찾지 못해"), (-3, True, "이미 지난 시간")],
)
def test_says_why_there_is_no_card(session, days, is_event, said):
    world = World(session)
    assert said in send(world, "이명지", days, is_event)
    assert world.cards() == []
    assert "이미 보낸 글" in send(world, "이명지", days, is_event)
    assert words.ACCEPTED in send(world, "모레 이명지")
    assert world.card()


def test_same_text_twice(session):
    world = World(session)
    assert words.ACCEPTED in send(world, "모레 이명지")
    assert "이미 보낸 글" in send(world, "모레 이명지")
