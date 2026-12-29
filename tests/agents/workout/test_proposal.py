from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from globee.adapters.open_meteo import SlotForecast
from globee.agents.workout import WorkoutAgent
from globee.agents.workout.models import WorkoutExercise, WorkoutLog, WorkoutSessionItem
from globee.bot.desk import Desk
from globee.core.api import create_app
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError
from globee.core.models import AgentInstallation, Approval, Outbox, Run
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from tests.fairies_world import FakeCalendar, FakeDiscord, FakeLLM

NOW = datetime(2026, 12, 24, 6, 30, tzinfo=ZoneInfo("Asia/Seoul"))


@pytest.fixture
def weather():
    adapter = Mock()
    adapter.forecast.return_value = SlotForecast(10, 0, 0)
    return adapter


@pytest.fixture
def workout(session, install, weather):
    installation = install(agent="workout")
    row = session.get(AgentInstallation, installation)
    row.config = {"lat": 37.5, "lon": 127.0}
    row.installed_at = NOW - timedelta(days=8)
    session.flush()

    calendar, discord = FakeCalendar(), FakeDiscord()

    def db():
        return nullcontext(session)

    agent = WorkoutAgent(
        db=db,
        today=NOW.date,
        now=lambda: NOW,
        llm=FakeLLM,
        calendar=lambda: calendar,
        discord=discord,
        weather=lambda: weather,
    )
    runner = Runner([agent], db=db)
    return runner, installation, calendar, discord


def test_scheduled_proposal_waits_for_approval_and_writes_once(workout, session):
    runner, installation, calendar, discord = workout
    runner.submit(
        installation,
        {
            "category": "상체",
            "text": "벤치 5x5",
            "done_on": "2026-12-20",
            "input_key": "log-1",
        },
    )
    assert session.scalar(select(Run)) is None
    calendar.add("busy", "기존 일정", NOW.replace(hour=18, minute=0))

    runner.run_scheduled("workout")
    runner.run_scheduled("workout")

    [run] = session.scalars(select(Run))
    assert run.business_key == "proposal:2026-12-24"
    assert run.status == S.WAITING_APPROVAL
    assert runner.card(run.id)["summary"][1] == "12/24 20:00~21:00 (한국 시각)"
    assert (
        session.scalar(select(Outbox).where(Outbox.kind == "approval_request")).status
        == "pending"
    )
    assert calendar.made == {}
    assert discord.tries == 0

    assert runner.decide(run.id, True, "user-1", choice="캘린더에 추가") == S.SUCCEEDED
    runner.run_scheduled("workout")

    [event] = calendar.made.values()
    assert event["title"] == "[운동] 상체 60분"
    assert len(calendar.items) == 2
    [card] = discord.posts.values()
    assert "[운동] 상체 60분" in card
    assert discord.tries == 1


def test_rejection_does_not_write(workout, session):
    runner, _, calendar, discord = workout
    runner.run_scheduled("workout")
    run_id = session.scalar(select(Run.id))

    assert runner.decide(run_id, False, "user-1", reason="피곤") == S.REJECTED
    assert session.get(Approval, run_id).reason == "피곤"
    assert calendar.made == {}
    assert discord.tries == 0


@pytest.mark.parametrize(
    ("failure", "expected", "remaining_events"),
    [(RejectedError, S.COMPENSATED, 0), (ResultUnknownError, S.MANUAL_REQUIRED, 1)],
)
def test_discord_failure_preserves_calendar_only_when_unknown(
    workout, session, failure, expected, remaining_events
):
    runner, _, calendar, discord = workout
    discord.fail = failure
    runner.run_scheduled("workout")
    run_id = session.scalar(select(Run.id))

    assert runner.decide(run_id, True, "user-1", choice="캘린더에 추가") == expected
    assert len(calendar.made) == 1
    assert len(calendar.items) == remaining_events
    assert discord.tries == 1
    assert discord.posts == {}


def test_today_log_suppresses_proposal(workout, session):
    runner, installation, calendar, discord = workout
    runner.submit(
        installation,
        {
            "category": "상체",
            "text": "벤치 5x5",
            "done_on": NOW.date().isoformat(),
            "input_key": "log-1",
        },
    )
    runner.run_scheduled("workout")

    [run] = session.scalars(select(Run))
    assert run.status == S.SKIPPED
    assert calendar.made == {}
    assert discord.tries == 0


def test_no_free_slot_leaves_proposal_skipped(workout, session):
    runner, _, calendar, discord = workout
    calendar.add("busy", "기존 일정", NOW, hours=48)

    runner.run_scheduled("workout")

    assert session.scalar(select(Run.status)) == S.SKIPPED
    assert calendar.made == {}
    assert discord.tries == 0


def test_past_slot_is_rejected_before_writing(workout, session):
    runner, _, calendar, discord = workout
    runner.run_scheduled("workout")
    runner.agents["workout"].now = lambda: NOW + timedelta(days=1)
    run_id = session.scalar(select(Run.id))

    assert runner.decide(run_id, True, "user-1", choice="캘린더에 추가") == S.FAILED
    assert calendar.made == {}
    assert discord.tries == 0


def test_routine_card_uses_saved_items_without_raw_text(workout, session):
    runner, installation, _, discord = workout
    record = WorkoutLog(
        installation_id=installation,
        category="상체",
        input_key="past-record",
        done_on=NOW.date() - timedelta(days=4),
        raw_text="원문만의 비밀 메모",
    )
    session.add_all(
        [
            record,
            WorkoutExercise(
                exercise_id=1,
                category="상체",
                name_en="Bench Press",
                aliases_ko=["벤치"],
            ),
        ]
    )
    session.flush()
    session.add(
        WorkoutSessionItem(
            log_id=record.id, exercise_id=1, sets=5, reps=5, weight_kg=60
        )
    )
    record.parse_status = "ok"
    session.flush()

    runner.run_scheduled("workout")
    run_id = session.scalar(select(Run.id))
    assert runner.decide(run_id, True, "user-1", choice="캘린더에 추가") == S.SUCCEEDED

    [card] = discord.posts.values()
    assert "벤치 · 5세트 · 5회 · 60kg" in card
    assert "비밀 메모" not in card


@pytest.mark.parametrize(
    ("part", "forecast", "place", "reason"),
    [
        ("유산소", SlotForecast(10, 0, 0), "야외", "야외 러닝"),
        ("유산소", SlotForecast(10, 0.5, 0), "헬스장", "러닝머신"),
        ("상체", SlotForecast(10, 0.5, 0), "헬스장", "강수"),
        ("상체", SlotForecast(0, 0, 1), "집", "폭설"),
        ("유산소", SlotForecast(-10, 0, 0), "집", "한파"),
        ("유산소", None, "헬스장", "예보를 확인하지 못"),
    ],
)
def test_forecast_selects_the_same_place_for_approval_and_writes(
    workout, session, weather, part, forecast, place, reason
):
    runner, installation, calendar, discord = workout
    row = session.get(AgentInstallation, installation)
    row.config = {**row.config, "split": [part]}
    session.flush()
    if forecast is None:
        weather.forecast.side_effect = LookupUnavailable
    else:
        weather.forecast.return_value = forecast

    runner.run_scheduled("workout")
    run_id = session.scalar(select(Run.id))
    summary = "\n".join(runner.card(run_id)["summary"])
    assert place in summary
    assert reason in summary
    assert calendar.made == {}
    assert discord.tries == 0

    assert runner.decide(run_id, True, "user-1", choice="캘린더에 추가") == S.SUCCEEDED
    [event] = calendar.made.values()
    assert event["location"] == place
    [card] = discord.posts.values()
    assert place in card and reason in card
    if place == "집":
        assert "맨몸 홈트" in card
    weather.forecast.assert_called_once()


@pytest.mark.parametrize(("part", "minutes"), [("상체", 30), ("유산소", 15)])
def test_light_choice_shortens_calendar_and_card(workout, session, part, minutes):
    runner, installation, calendar, discord = workout
    row = session.get(AgentInstallation, installation)
    row.config = {**row.config, "split": [part]}
    session.flush()
    runner.run_scheduled("workout")
    run_id = session.scalar(select(Run.id))
    card = runner.card(run_id)
    assert card["choices"] == ["캘린더에 추가", "오늘은 가볍게"]
    assert card["reject_label"] == "오늘은 패스"

    assert runner.decide(run_id, True, "user-1", choice="오늘은 가볍게") == S.SUCCEEDED
    [event] = calendar.made.values()
    assert datetime.fromisoformat(event["end"]) - datetime.fromisoformat(
        event["start"]
    ) == timedelta(minutes=minutes)
    assert f"{part} {minutes}분" in event["title"]
    assert f"{part} {minutes}분" in next(iter(discord.posts.values()))


def test_switch_restarts_workout_week_only_when_reenabled(workout, session, weather):
    runner, installation_id, _, _ = workout
    row = session.get(AgentInstallation, installation_id)
    first_install = row.installed_at
    runner.configure(installation_id, {}, enabled=True)
    assert row.reenabled_at is None
    runner.configure(installation_id, {}, enabled=False)
    assert row.reenabled_at is None
    runner.configure(installation_id, {}, enabled=True)
    assert row.reenabled_at is not None
    assert row.installed_at == first_install
    reenabled = row.reenabled_at
    runner.configure(installation_id, {}, enabled=True)
    assert row.reenabled_at == reenabled

    # 고정된 서울 날짜로 새 주의 첫 3일과 제안 가능 시점을 검증한다.
    row.reenabled_at = NOW
    row.config = {**row.config, "weekly_goal": 7}
    session.flush()
    runner.run_scheduled("workout")
    assert session.scalar(select(Run.status)) == S.SKIPPED
    weather.forecast.assert_not_called()

    agent = runner.agents["workout"]
    three_days_later = NOW + timedelta(days=3)
    agent.now = lambda: three_days_later
    agent.today = three_days_later.date
    runner.run_scheduled("workout")
    assert (
        session.scalar(select(Run.status).where(Run.status == S.WAITING_APPROVAL))
        == S.WAITING_APPROVAL
    )
    weather.forecast.assert_called_once()


def test_pending_legacy_light_choice_can_still_be_approved(
    workout, session, monkeypatch
):
    runner, _, calendar, _ = workout
    agent = runner.agents["workout"]
    current_card = agent.approval_card

    def legacy_card(state):
        card = current_card(state)
        card.choices = ["넣어 줘", "가볍게"]
        return card

    with monkeypatch.context() as patch:
        patch.setattr(agent, "approval_card", legacy_card)
        runner.run_scheduled("workout")

    run_id = session.scalar(select(Run.id))
    assert runner.card(run_id)["choices"] == ["넣어 줘", "가볍게"]
    assert runner.decide(run_id, True, "user-1", choice="가볍게") == S.SUCCEEDED
    [event] = calendar.made.values()
    assert event["title"] == "[운동] 상체 30분"


@pytest.mark.parametrize(("button", "written"), [(0, 1), (1, 1), (2, 0)])
def test_discord_manual_proposal_reuses_approval_flow(
    workout, session, button, written
):
    runner, installation, calendar, discord = workout
    row = session.get(AgentInstallation, installation)
    row.installed_at = NOW
    session.flush()
    desk = Desk(runner, row.workspace_id, db=runner.db)

    runner.run_scheduled("workout")
    assert session.scalar(select(Run.status)) == S.SKIPPED
    assert desk.recommend_workout() == "추천을 준비했어요. 채널에 승인 카드를 올릴게요."
    assert "이미 승인 대기 중" in desk.recommend_workout()
    [card] = desk.pending()
    assert [choice["label"] for choice in card.buttons] == [
        "캘린더에 추가",
        "오늘은 가볍게",
        "오늘은 패스",
    ]
    assert "요청하신 운동 루틴이에요." in card.lines
    assert calendar.made == {}
    assert discord.tries == 0

    desk.mark_posted(card.id)
    desk.answer(card.id, button, "discord:1")
    desk.answer(card.id, button, "discord:1")
    assert len(calendar.made) == len(discord.posts) == written
    assert "이미 처리했어요" in desk.recommend_workout()
    if written:
        [event] = calendar.made.values()
        assert ("30분" if button == 1 else "60분") in event["title"]


def test_web_recommendation_is_for_the_owner_of_an_enabled_fairy(workout, session):
    runner, installation, _, _ = workout
    row = session.get(AgentInstallation, installation)
    app = create_app(runner, {"owner": "user-1", "other": "user-2"}.get)
    path = f"/workspaces/{row.workspace_id}/agents/workout/recommend"
    with TestClient(app) as client:
        owner = {"Authorization": "Bearer owner"}
        assert client.post(path).status_code == 401
        other = client.post(path, headers={"Authorization": "Bearer other"})
        assert other.status_code == 403

        first = client.post(path, headers=owner).json()
        assert (first["status"], first["existing"]) == ("WAITING_APPROVAL", False)
        assert first["message"] == "추천을 준비했어요. 승인 카드를 확인해 주세요."
        again = client.post(path, headers=owner).json()
        assert again["existing"] and "이미 승인 대기 중" in again["message"]
        assert "채널" not in again["message"]

        runner.configure(installation, None, False)
        off = client.post(path, headers=owner)
        assert off.status_code == 422 and off.json()["code"] == "INVALID_INPUT"


def test_failed_recommendation_can_be_requested_again_the_same_day(
    workout, session, monkeypatch
):
    runner, installation, calendar, discord = workout
    row = session.get(AgentInstallation, installation)
    desk = Desk(runner, row.workspace_id, db=runner.db)

    with monkeypatch.context() as broken:
        broken.setattr(calendar, "busy", Mock(side_effect=LookupUnavailable))
        runner.run_scheduled("workout")  # 아침 정기 실행이 실패한다
        for _ in range(2):  # 눌러도 또 실패하면 다시 누를 수 있다
            assert "다시 요청해 주세요" in desk.recommend_workout()

    assert desk.recommend_workout() == "추천을 준비했어요. 채널에 승인 카드를 올릴게요."
    runs = session.execute(select(Run.attempt, Run.status).order_by(Run.attempt))
    assert [tuple(run) for run in runs] == [
        (1, S.FAILED),
        (2, S.FAILED),
        (3, S.FAILED),
        (4, S.WAITING_APPROVAL),
    ]
    assert "이미 승인 대기 중" in desk.recommend_workout()

    # 다시 시도해서 만든 제안도 승인하면 한 번만 쓰고 그날은 끝난다
    [card] = desk.pending()
    desk.mark_posted(card.id)
    desk.answer(card.id, 0, "discord:1")
    assert "이미 처리했어요" in desk.recommend_workout()
    assert len(calendar.made) == len(discord.posts) == 1


def test_recommendation_after_a_clean_write_failure_writes_once(
    workout, session, monkeypatch
):
    """승인한 뒤라도 FAILED면 만든 것이 없어, 다시 요청해도 일정이 겹치지 않는다."""
    runner, installation, calendar, discord = workout
    agent = runner.agents["workout"]
    assert runner.run_requested(installation) == (S.WAITING_APPROVAL, False)
    first = session.scalar(select(Run.id))
    with monkeypatch.context() as late:
        late.setattr(agent, "now", lambda: NOW + timedelta(days=2))
        choice = "캘린더에 추가"
        assert runner.decide(first, True, "user-1", choice=choice) == S.FAILED
    session.expire_all()  # 시험만 세션을 같이 써서 옛 상태가 남는다
    assert calendar.made == {} and discord.tries == 0

    assert runner.run_requested(installation) == (S.WAITING_APPROVAL, False)
    second = session.scalar(select(Run.id).where(Run.attempt == 2))
    assert runner.decide(second, True, "user-1", choice=choice) == S.SUCCEEDED
    assert len(calendar.items) == len(discord.posts) == 1
    session.expire_all()
    assert runner.run_requested(installation) == (S.SUCCEEDED, True)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(ResultUnknownError, S.MANUAL_REQUIRED), (None, S.REJECTED)],
)
def test_unclear_or_rejected_recommendation_is_not_repeated(
    workout, session, failure, expected
):
    runner, installation, _, discord = workout
    discord.fail = failure
    runner.run_requested(installation)
    run_id = session.scalar(select(Run.id))
    approved = failure is not None
    choice = "캘린더에 추가" if approved else None
    assert runner.decide(run_id, approved, "user-1", choice=choice) == expected

    session.expire_all()  # 시험만 세션을 같이 써서 옛 상태가 남는다
    assert runner.run_requested(installation) == (expected, True)
    assert len(session.scalars(select(Run)).all()) == 1
