from contextlib import nullcontext
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import DataError

from globee.agents.dog import DogAgent, DogConfig
from globee.agents.dog.models import DogListing
from globee.agents.dog.rules import SEOUL
from globee.core.contract import Action
from globee.core.errors import InvalidInput, LookupUnavailable
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from globee.core.store import get_run

TEXT = "OO동 123-4 OO빌라 3층 투룸, 전용 49㎡, 전세 2억 9천"


class FakeCalendar:
    def __init__(self):
        self.events = {}
        self.taken = []  # 바쁜 시간

    def busy(self, start, end):
        return self.taken

    def create_event_action(self):
        def create(data, marker):
            self.events[marker] = data
            return marker

        return Action(
            name="calendar.create_event",
            do=create,
            undo=self.events.pop,
            verify=lambda external_id: external_id in self.events,
            find_existing=lambda marker: marker if marker in self.events else None,
        )


@pytest.fixture
def calendar():
    return FakeCalendar()


@pytest.fixture
def runner(session, calendar):
    def db():
        return nullcontext(session)

    return Runner([DogAgent(calendar=lambda: calendar, db=db)], db=db)


@pytest.fixture
def installation(install):
    return install(agent="dog")


def test_listing_to_calendar(session, runner, calendar, installation):
    visit = (datetime.now(SEOUL) + timedelta(days=3)).replace(microsecond=0)
    runner.submit(installation, {"text": TEXT, "visit_at": visit.isoformat()})
    [run_id] = runner.run_pending(installation)

    card = runner.card(run_id)
    assert card["title"] == "🔴 위험 · OO동 OO빌라 · 전세 29,000만 원"
    assert "가상 자료" in card["summary"][0]
    assert "93.5%" in card["summary"][1]
    assert calendar.events == {}  # 승인 전에는 아무것도 없다

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["title"] == "[전세] 🔴 위험 OO동 OO빌라 집보기"
    assert datetime.fromisoformat(event["start"]) == visit
    assert datetime.fromisoformat(event["end"]) == visit + timedelta(hours=1)
    assert event["allow_overlap"] is False


def test_overlap_is_shown_before_approval(runner, calendar, installation):
    calendar.taken = [(datetime.now(SEOUL), datetime.now(SEOUL))]
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    assert "다른 일정이 있어요" in runner.card(run_id)["planned"][1]

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["allow_overlap"] is True


def test_calendar_trouble_still_shows_the_card(
    monkeypatch, runner, calendar, installation
):
    def trouble(start, end):
        raise LookupUnavailable

    monkeypatch.setattr(calendar, "busy", trouble)
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    assert "확인하지 못했어요" in runner.card(run_id)["planned"][1]

    runner.decide(run_id, approved=True, by="user-1")
    [event] = calendar.events.values()
    assert event["allow_overlap"] is False


def test_paused_before_overlap_was_added(runner, calendar, installation):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    saved = runner.checkpointer.blobs  # 예전 코드가 저장한 상태처럼 overlap을 지운다
    for key in [key for key in saved if key[2] == "overlap"]:
        del saved[key]

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["allow_overlap"] is False


def test_reject_makes_nothing(runner, calendar, installation):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)

    assert runner.decide(run_id, approved=False, by="user-1") == S.REJECTED
    assert calendar.events == {}


def test_same_listing_runs_once(runner, installation, install):
    first = runner.submit(installation, {"text": TEXT})
    assert len(runner.run_pending(installation)) == 1

    assert runner.submit(installation, {"text": TEXT + "\n"}) == first
    assert runner.run_pending(installation) == []
    assert runner.run_pending(install("KANT", agent="dog")) == []


def _set_saved_start(runner, start: datetime) -> None:
    """승인 대기 중인 체크포인트의 방문 시각을 바꾼다."""
    saved = runner.checkpointer.blobs
    for key in [key for key in saved if key[2] == "start"]:
        saved[key] = runner.checkpointer.serde.dumps_typed(start.isoformat())


def test_visit_passed_before_schedule_fails_without_approval_card(
    session, monkeypatch, runner, calendar, installation
):
    busy_called = False

    def busy(start, end):
        nonlocal busy_called
        busy_called = True
        return []

    monkeypatch.setattr(calendar, "busy", busy)
    runner.submit(installation, {"text": TEXT})
    past = datetime(2020, 1, 1, tzinfo=SEOUL)
    monkeypatch.setattr("globee.agents.dog.visit_time", lambda now, wanted: past)
    [run_id] = runner.run_pending(installation)

    run = get_run(session, run_id)
    assert run.status == S.FAILED
    assert run.errors == ["RejectedError"]
    assert busy_called is False
    assert calendar.events == {}


def test_visit_passed_while_waiting(session, runner, calendar, installation):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    assert get_run(session, run_id).status == S.WAITING_APPROVAL

    past = datetime(2020, 1, 1, tzinfo=SEOUL)
    _set_saved_start(runner, past)

    assert runner.decide(run_id, approved=True, by="user-1") == S.FAILED
    assert get_run(session, run_id).errors == ["RejectedError"]
    assert calendar.events == {}


def test_failed_listing_runs_again_when_sent_again(
    session, monkeypatch, runner, calendar, installation
):
    def fail_once():
        with monkeypatch.context() as m:
            past = datetime(2020, 1, 1, tzinfo=SEOUL)
            m.setattr("globee.agents.dog.visit_time", lambda now, wanted: past)
            [run_id] = runner.run_pending(installation)
        assert get_run(session, run_id).status == S.FAILED
        return run_id

    listing = runner.submit(installation, {"text": TEXT})
    first = fail_once()
    assert runner.run_pending(installation) == []  # 스케줄이 저절로 다시 하지 않는다

    visit = (datetime.now(SEOUL) + timedelta(days=3)).replace(microsecond=0)
    again = {"text": TEXT, "visit_at": visit.isoformat()}
    assert runner.submit(installation, again) == listing
    runner.submit(installation, again)  # 두 번 눌러도 한 번만 다시 한다
    [second] = runner.run_pending(installation)
    assert second != first
    assert get_run(session, second).attempt == 2

    assert runner.decide(second, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert datetime.fromisoformat(event["start"]) == visit

    runner.submit(installation, again)
    assert runner.run_pending(installation) == []  # 성공한 뒤에는 다시 하지 않는다


@pytest.mark.parametrize("status", [s for s in S if s != S.FAILED])
def test_only_failed_listing_runs_again(session, runner, installation, status):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    get_run(session, run_id).status = status
    session.flush()

    runner.submit(installation, {"text": TEXT})
    assert runner.run_pending(installation) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"text": "  "},
        {"text": "가" * 5001},
        {"text": TEXT, "visit_at": "내일"},
        {"text": TEXT, "visit_at": 20261226},
        {"text": TEXT, "visit_at": "2020-01-01T11:00:00+09:00"},
        {"text": TEXT, "visit_at": "9999-12-31T23:00:00-05:00"},
    ],
)
def test_bad_input_is_not_saved(session, runner, installation, payload):
    with pytest.raises(InvalidInput):
        runner.submit(installation, payload)
    assert session.scalar(select(func.count()).select_from(DogListing)) == 0


def test_db_error_hides_listing_text(runner, installation):
    with pytest.raises(DataError) as caught:
        runner.submit(installation, {"text": "비밀 원문\x00"})
    assert "비밀 원문" not in str(caught.value)


@pytest.mark.parametrize("config", [{"danger_ratio_pct": 90}, {"danger_ratio_pct": 65}])
def test_loose_settings_are_refused(config):
    with pytest.raises(ValidationError):
        DogConfig(**config)


def test_retry_button_and_sending_again_do_not_collide(
    session, monkeypatch, runner, installation
):
    past = datetime(2020, 1, 1, tzinfo=SEOUL)
    with monkeypatch.context() as m:
        m.setattr("globee.agents.dog.visit_time", lambda now, wanted: past)
        runner.submit(installation, {"text": TEXT})
        [first] = runner.run_pending(installation)
        second = runner.retry(first)  # 버튼으로 다시 했는데 또 실패
    assert get_run(session, second).status == S.FAILED

    runner.submit(installation, {"text": TEXT})
    [third] = runner.run_pending(installation)
    assert get_run(session, third).attempt == 3
    assert runner.retry(first) == third  # 뒤의 실행이 있으면 새로 만들지 않는다


def test_retry_button_takes_the_newly_sent_visit_time(
    session, monkeypatch, runner, calendar, installation
):
    past = datetime(2020, 1, 1, tzinfo=SEOUL)
    with monkeypatch.context() as m:
        m.setattr("globee.agents.dog.visit_time", lambda now, wanted: past)
        runner.submit(installation, {"text": TEXT})
        [first] = runner.run_pending(installation)
    visit = (datetime.now(SEOUL) + timedelta(days=3)).replace(microsecond=0)
    runner.submit(installation, {"text": TEXT, "visit_at": visit.isoformat()})

    second = runner.retry(first)  # 스케줄보다 버튼이 먼저
    assert runner.run_pending(installation) == []
    assert runner.decide(second, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert datetime.fromisoformat(event["start"]) == visit
