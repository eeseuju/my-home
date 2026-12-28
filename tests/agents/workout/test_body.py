from contextlib import nullcontext
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from globee.agents.workout import WorkoutAgent
from globee.agents.workout.body import calculate_bmi
from globee.agents.workout.models import WorkoutLog
from globee.core.api import create_app
from globee.core.models import AgentInstallation
from globee.core.runner import Runner


def test_bmi():
    assert calculate_bmi(80, 200) == 20


@pytest.fixture
def body(session, install):
    installation = install(agent="workout")
    row = session.get(AgentInstallation, installation)
    runner = Runner([WorkoutAgent()], db=lambda: nullcontext(session))
    app = create_app(runner, {"owner": "user-1", "other": "user-2"}.get)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer owner"
        yield client, f"/workspaces/{row.workspace_id}/agents/workout", installation


def test_body_upsert_and_height_history(body):
    client, path, _ = body
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    first = path + f"/body-metrics/{today - timedelta(days=1)}"
    second = path + f"/body-metrics/{today}"
    assert client.put(first, json={"weight_kg": 80}).status_code == 422
    assert (
        client.put(first, json={"weight_kg": 80, "height_cm": 200}).json()["bmi"] == 20
    )
    assert client.put(second, json={"weight_kg": 88}).json()["height_cm"] == 200
    assert client.put(second, json={"weight_kg": 90, "height_cm": 180}).json()[
        "bmi"
    ] == pytest.approx(90 / 1.8**2)
    assert client.put(first, json={"weight_kg": 84}).json()["bmi"] == 21
    response = client.get(path + "/body-metrics")
    assert response.headers["Cache-Control"] == "no-store"
    assert [r["height_cm"] for r in response.json()] == [180, 200]
    assert client.delete(second).status_code == 204
    assert len(client.get(path + "/body-metrics").json()) == 1


def test_body_owner_and_invalid_input(body):
    client, path, _ = body
    date = datetime.now(ZoneInfo("Asia/Seoul")).date()
    metrics = path + "/body-metrics"
    entry = metrics + f"/{date}"
    report = path + "/body-report"
    data = {"weight_kg": 80, "height_cm": 180}
    assert client.put(entry, json=data).status_code == 200
    invalid = client.put(entry, json={**data, "weight_kg": "private-value"})
    assert invalid.status_code == 422
    assert "private-value" not in invalid.text
    assert client.put(entry, json={**data, "bmi": 99}).status_code == 422
    client.headers["Authorization"] = "Bearer other"
    assert client.get(metrics).status_code == 403
    assert client.get(report).status_code == 403
    assert client.put(entry, json=data).status_code == 403
    assert client.delete(entry).status_code == 403


def test_body_report_ranges_and_missing_values(body, session):
    client, path, installation = body
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    first, middle = today - timedelta(days=60), today - timedelta(days=10)
    for day, weight, fat in [(first, 83, 25), (middle, 80, None), (today, 79.2, 23.8)]:
        response = client.put(
            path + f"/body-metrics/{day}",
            json={"weight_kg": weight, "height_cm": 180, "body_fat_pct": fat},
        )
        assert response.status_code == 200
        if day == first:
            assert (
                client.get(path + "/body-report").json()["previous_comparison"] is None
            )
    for n, category, day in [
        (1, "상체", today),
        (2, "하체", today),
        (3, "코어", first),
    ]:
        session.add(
            WorkoutLog(
                installation_id=installation,
                input_key=str(n),
                category=category,
                raw_text="",
                done_on=day,
                parse_status="ok",
            )
        )
    session.flush()
    report = client.get(path + "/body-report").json()
    previous = report["previous_comparison"]
    assert previous["from"] == middle.isoformat()
    assert previous["changes"]["weight_kg"] == pytest.approx(-0.8)
    assert previous["changes"]["body_fat_pct"] is None
    assert len(report["periods"]["30"]["measurements"]) == 2
    assert report["periods"]["30"]["workout_days"] == 1
    assert report["periods"]["30"]["workouts_by_category"] == {"상체": 1, "하체": 1}
    assert report["periods"]["90"]["workout_days"] == 2
    assert report["periods"]["90"]["comparison"]["changes"][
        "body_fat_pct"
    ] == pytest.approx(-1.2)
