from contextlib import nullcontext
from datetime import date

import pytest

from globee.agents.workout import WorkoutAgent
from globee.agents.workout.models import WorkoutExercise
from globee.core.models import AgentInstallation
from globee.core.runner import Runner

TODAY = date(2026, 12, 24)


@pytest.fixture
def workout(session, install):
    session.add(
        WorkoutExercise(
            exercise_id=1, name_en="Squat", aliases_ko=["스쿼트"], category="하체"
        )
    )

    def db():
        return nullcontext(session)

    def add(name):
        found = install(name, agent="workout")
        row = session.get(AgentInstallation, found)
        row.config = {"lat": 37.5, "lon": 127.0}
        session.flush()
        return found

    return Runner([WorkoutAgent(db=db, today=lambda: TODAY)], db=db), add


def record(runner, installation, day, key, **values):
    runner.submit(
        installation,
        {"category": "하체", "done_on": day, "input_key": key, "mode": "day", **values},
    )


def test_recent_logs_newest_first_with_exercises(workout):
    runner, add = workout
    mine = add("home")
    items = [{"exercise_id": 1, "sets": 5, "reps": 5}]
    record(runner, mine, "2026-12-21", "a", mode="selected", items=items)
    record(runner, mine, "2026-12-23", "b")

    logs = runner.view(mine, {"logs": "recent"})["logs"]

    assert [(log["category"], log["done_on"], log["items"]) for log in logs] == [
        ("하체", "2026-12-23", []),
        ("하체", "2026-12-21", ["스쿼트 · 5세트 · 5회"]),
    ]


def test_recent_logs_hide_other_globes_and_written_text(workout):
    runner, add = workout
    mine, other = add("home"), add("office")
    record(runner, other, "2026-12-23", "a")
    assert runner.view(mine, {"logs": "recent"}) == {"logs": []}

    [log] = runner.view(other, {"logs": "recent"})["logs"]
    assert set(log) == {"id", "category", "done_on", "items"}
