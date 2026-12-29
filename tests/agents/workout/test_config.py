from datetime import time

import pytest
from pydantic import ValidationError

from globee.agents.workout.config import WorkoutConfig

SEOUL_SPOT = {"lat": 37.5, "lon": 127.0}  # 가상 위치


def test_defaults_follow_blueprint():
    config = WorkoutConfig(**SEOUL_SPOT)

    assert config.split == ["상체", "하체", "유산소", "코어"]
    assert config.weekly_goal == 3
    assert config.weekday_window.end == time(21, 30)
    assert config.sleep_window.start == time(22, 0)
    assert config.quiet_hours == "23:00-08:00"  # 공통 설정(AgentConfig)에서 온다


def test_reads_times_from_json_text():
    config = WorkoutConfig(
        **SEOUL_SPOT, weekday_window={"start": "19:00", "end": "21:00"}
    )

    assert config.weekday_window.start == time(19, 0)


def test_sleep_window_can_cross_midnight():
    config = WorkoutConfig(
        **SEOUL_SPOT, sleep_window={"start": "23:00", "end": "07:00"}
    )

    assert config.sleep_window.end == time(7, 0)


def test_location_defaults_to_seoul_city_hall():
    config = WorkoutConfig()

    assert (config.lat, config.lon) == (37.5665, 126.9780)
    assert WorkoutConfig(**SEOUL_SPOT).lat == 37.5  # 보낸 값이 먼저다


@pytest.mark.parametrize(
    "changes",
    [
        {"split": []},
        {"split": ["상체", "상체"]},
        {"split": ["등"]},  # DB check에 없는 부위
        {"weekly_goal": 0},
        {"weekly_goal": 8},
        {"weekday_window": {"start": "21:30", "end": "18:00"}},
        {"weekend_window": {"start": "09:00", "end": "09:00"}},
        {"sleep_window": {"start": "22:00", "end": "22:00"}},
        {"travel_minutes": 181},
        {"lat": 51.5},  # 한국 밖
        {"rain_mm_per_h": 0},
        {"cold_celsius": 5},
        {"quiet_hours": "밤"},
    ],
)
def test_bad_settings_are_refused(changes):
    with pytest.raises(ValidationError):
        WorkoutConfig(**{**SEOUL_SPOT, **changes})
