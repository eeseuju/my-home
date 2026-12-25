"""시각 없이 "점심"처럼 때만 적으면 그 때의 시각으로 잡고, 짐작했다고 알린다."""

import pytest

from tests.fairies_world import World

WARNING = "⚠️ 시각이 없어서 기본 시각으로 잡았어요"


@pytest.mark.parametrize(
    ("start_time", "part", "clock", "guessed"),
    [
        (None, "아침", "09:00", True),
        (None, "점심", "12:00", True),
        (None, "저녁", "19:00", True),
        (None, "밤", "21:00", True),
        (None, None, "10:00", True),
        ("07:00", "저녁", "07:00", False),  # 적은 시각이 먼저다
    ],
)
def test_part_of_day(session, start_time, part, clock, guessed):
    world = World(session)
    world.llm.answers["TextEvent"] = {
        "is_event": True,
        "title": "약속",
        "date": "2027-01-06",
        "start_time": start_time,
        "part_of_day": part,
        "minutes": 60,
    }
    world.desk.submit("calendar", {"kind": "text", "text": "다음주 수요일 약속"})
    card = world.card()
    assert any(clock in line for line in card.lines)
    assert (WARNING in card.lines) is guessed
