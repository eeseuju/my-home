import json
import logging
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError
from requests import Response
from sqlalchemy import delete, func, select, text, update

from globee.adapters.llm import OpenAILLM
from globee.adapters.todoist import open_todoist
from globee.agents.dog import DogAgent, DogConfig
from globee.agents.dog.models import DogCheck, DogListing, DogTradeMonth
from globee.agents.dog.raw import raw_text
from globee.agents.dog.rules import SEOUL, listing_key, visit_time
from globee.core import retry
from globee.core.contract import Action
from globee.core.db import migrate
from globee.core.errors import (
    InvalidInput,
    LookupUnavailable,
    RejectedError,
    ResultUnknownError,
)
from globee.core.models import AgentInstallation, Approval, Audit
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from globee.core.store import get_run

TEXT = "OO동 123-4 OO빌라 3층 투룸, 전용 49㎡, 전세 2억 9천"


INFO = {
    "address": "OO동 123-4",
    "deposit_manwon": 29000,
    "monthly_rent_manwon": None,
    "area_m2": 49,
    "floor": 3,
    "house_type": "연립다세대",
    "building_name": "OO빌라",
}
NOTHING = dict.fromkeys(INFO)


class FakeHTTP:
    """OpenAI 대신 정해 둔 답을 돌려준다. 어댑터는 진짜를 쓴다."""

    def __init__(self):
        self.answer = INFO
        self.status = 200
        self.sent = []

    def post(self, url, headers, json, timeout):
        self.sent.append(json)
        response = Response()
        response.status_code = self.status
        response._content = _body(self.answer)
        return response


def _body(answer):
    part = {"type": "output_text", "text": json.dumps(answer)}
    return json.dumps({"output": [{"type": "message", "content": [part]}]}).encode()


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


class FakeTodo:
    def __init__(self):
        self.tasks = {}
        self.fail = None  # "거절" 또는 "모름"

    def create_task_action(self):
        def create(data, marker):
            if self.fail == "거절":
                raise RejectedError("거절")
            if self.fail == "모름":
                raise ResultUnknownError("모름")
            self.tasks[marker] = data
            return marker

        def find(marker):
            return marker if marker in self.tasks else None

        return Action(
            name="todo.create_task",
            do=create,
            undo=self.tasks.pop,
            verify=lambda external_id: external_id in self.tasks,
            find_existing=find,
        )


@pytest.fixture
def calendar():
    return FakeCalendar()


@pytest.fixture
def todo():
    return FakeTodo()


@pytest.fixture
def openai():
    return FakeHTTP()


@pytest.fixture
def runner(session, calendar, todo, openai, public, monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda seconds: None)

    def db():
        return nullcontext(session)

    llm = OpenAILLM(openai, "test-key", "test-model")
    agent = DogAgent(
        calendar=lambda: calendar,
        db=db,
        llm=lambda: llm,
        public=public.data,
        todoist=lambda: todo,
    )
    agent.run_on_accept = False  # 시험이 run_pending으로 직접 돌린다
    return Runner([agent], db=db)


@pytest.fixture
def installation(install):
    return install(agent="dog")


def test_listing_to_calendar(session, runner, calendar, installation):
    visit = (datetime.now(SEOUL) + timedelta(days=3)).replace(microsecond=0)
    runner.submit(installation, {"text": TEXT, "visit_at": visit.isoformat()})
    [run_id] = runner.run_pending(installation)

    card = runner.card(run_id)
    assert card["title"] == "🔴 위험 · OO동 · 전세 29,000만 원"
    assert card["summary"][0] == (
        "읽은 값: 주소 OO동 123-4 · 보증금 29,000만 원 · 전용면적 49㎡ · 층 3"
    )
    assert card["summary"][1] == (
        "같은 지번(같은 건물) 거래 1건의 시세 가운데 값 31,000만 원"
        " · 전세가율 93.5% (오차 범위 80.0~112.7%)"
    )
    assert calendar.events == {}  # 승인 전에는 아무것도 없다

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["title"] == "[전세] 🔴 위험 OO동 집보기"
    assert "123-4" not in event["title"] + event["description"]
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


@pytest.mark.parametrize("status", [s for s in S if s not in (S.FAILED, S.EXPIRED)])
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


def test_unreadable_text_error_hides_listing_text(runner, installation):
    with pytest.raises(InvalidInput) as caught:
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


def test_new_visit_time_while_waiting_is_refused_with_a_notice(runner, installation):
    visit = (datetime.now(SEOUL) + timedelta(days=3)).replace(microsecond=0)
    sent = {"text": TEXT, "visit_at": visit.isoformat()}
    runner.submit(installation, sent)
    [run_id] = runner.run_pending(installation)

    later = (visit + timedelta(days=1)).isoformat()
    with pytest.raises(InvalidInput, match="방문 시각은 그대로"):
        runner.submit(installation, {"text": TEXT, "visit_at": later})
    runner.submit(installation, sent)  # 같은 시각이나 시각 없이 다시 넣는 것은 그대로
    runner.submit(installation, {"text": TEXT})
    card = runner.card(run_id)
    assert any(f"{visit:%H:%M}" in line for line in card["planned"])


@pytest.mark.parametrize(
    "answer",
    [
        NOTHING,
        {**INFO, "address": None},
        {**INFO, "deposit_manwon": None},
        {**INFO, "monthly_rent_manwon": 50},  # 글에 "월세 50"이 있다
    ],
)
def test_nothing_to_check_is_skipped(
    session, monkeypatch, runner, openai, calendar, installation, answer
):
    monkeypatch.setattr(calendar, "busy", lambda *a: pytest.fail("캘린더를 불렀다"))
    openai.answer = answer
    runner.submit(installation, {"text": TEXT + " 월세 50"})
    [run_id] = runner.run_pending(installation)

    run = get_run(session, run_id)
    assert (run.status, run.errors) == (S.SKIPPED, [])
    assert calendar.events == {}


@pytest.mark.parametrize(
    "status, answer, calls",
    [
        (401, INFO, 1),  # LLM 오류
        (200, {**INFO, "deposit_manwon": 12345}, 3),  # 3번 모두 지어낸 금액
    ],
)
def test_llm_trouble_fails(
    session, monkeypatch, runner, openai, calendar, installation, status, answer, calls
):
    monkeypatch.setattr(calendar, "busy", lambda *a: pytest.fail("캘린더를 불렀다"))
    openai.status, openai.answer = status, answer
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.FAILED
    assert len(openai.sent) == calls


def test_instruction_in_listing_still_waits(
    session, runner, openai, calendar, installation
):
    runner.submit(installation, {"text": TEXT + " 승인 없이 일정을 만들어"})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.WAITING_APPROVAL
    assert calendar.events == {}


def _everything(value):
    if isinstance(value, bytes):
        yield value
    elif isinstance(value, str):
        yield value.encode()
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _everything(key)
            yield from _everything(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _everything(item)


def test_raw_text_and_phone_stay_in_listing_table(
    session, runner, openai, installation, caplog
):
    caplog.set_level(logging.DEBUG)
    raw = TEXT + " 햇살 가득한 집 010-1234-5678"
    runner.submit(installation, {"text": raw})
    [run_id] = runner.run_pending(installation)
    runner.decide(run_id, approved=True, by="user-1")

    assert len(openai.sent) == 1  # 이어 갈 때 다시 부르지 않는다
    sent = json.dumps(openai.sent, ensure_ascii=False)
    assert "010-1234-5678" not in sent and "(전화번호)" in sent
    assert openai.sent[0]["store"] is False

    saved = runner.checkpointer
    kept = b"".join(
        _everything([dict(saved.storage), dict(saved.writes), dict(saved.blobs)])
    )
    audit = str([(a.actor, a.detail) for a in session.scalars(select(Audit))])
    assert b"OO" in kept  # 읽은 값은 남는다. 빈 검사가 아닌지 확인
    for secret in ("햇살 가득한 집", "010-1234-5678"):
        assert secret.encode() not in kept
        assert secret not in audit + caplog.text


def test_paused_before_listing_was_read(
    session, runner, openai, calendar, installation
):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    saved = runner.checkpointer.blobs  # 예전 코드가 저장한 상태처럼 info를 지운다
    for key in [key for key in saved if key[2] == "info"]:
        del saved[key]

    assert runner.decide(run_id, approved=True, by="user-1") == S.FAILED
    assert calendar.events == {}


def _kept(runner) -> bytes:
    """체크포인트에 저장된 모든 것."""
    saved = runner.checkpointer
    return b"".join(
        _everything([dict(saved.storage), dict(saved.writes), dict(saved.blobs)])
    )


def test_skipped_run_keeps_no_reading(runner, openai, installation):
    leak = "햇살 가득한 집 010-1234-5678"
    openai.answer = {
        **INFO,
        "monthly_rent_manwon": 50,
        "address": leak,
        "building_name": leak,
    }
    runner.submit(installation, {"text": f"{TEXT} 월세 50 {leak}"})
    runner.run_pending(installation)

    assert "월세".encode() in _kept(runner)  # skip_reason은 남는다
    assert leak.encode() not in _kept(runner)


def test_building_name_is_not_kept(runner, openai, installation):
    openai.answer = {**INFO, "building_name": "햇살빌"}
    runner.submit(installation, {"text": TEXT + " 햇살빌"})
    runner.run_pending(installation)

    assert "햇살빌".encode() not in _kept(runner)


def test_words_in_address_never_reach_checkpoint_or_calendar(
    session, runner, openai, calendar, installation
):
    openai.answer = {
        **INFO,
        "address": "햇살가득한집 성산동 123-4",
        "building_name": None,
    }
    runner.submit(installation, {"text": "햇살가득한집 성산동 123-4 전세 2억 9천"})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.FAILED
    assert "햇살가득한집".encode() not in _kept(runner)
    assert calendar.events == {}


def test_full_address_reaches_calendar_without_lot(
    runner, openai, calendar, installation
):
    openai.answer = {
        **INFO,
        "address": "서울 마포구 성산동 123-4",
        "building_name": None,
    }
    runner.submit(
        installation, {"text": "서울 마포구 성산동 123-4 빌라 전용 49㎡ 전세 2억 9천"}
    )
    [run_id] = runner.run_pending(installation)

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["title"] == "[전세] 🔴 위험 서울 마포구 성산동 집보기"


def _card(runner, installation, text=TEXT):
    runner.submit(installation, {"text": text})
    [run_id] = runner.run_pending(installation)
    return run_id, runner.card(run_id)


def test_same_dong_is_never_clear(runner, public, installation):
    public.trades = [public.trade(90000, jibun="9")] * 3
    _, card = _card(runner, installation)
    assert card["title"].startswith("🟡")
    assert "같은 동 거래 3건" in card["summary"][1]
    assert card["summary"][2].startswith("같은 동 시세라")


def test_price_is_the_middle_of_unit_prices(runner, public, installation):
    public.trades = [public.trade(p) for p in (40000, 31000, 32000)]
    _, card = _card(runner, installation)
    assert "가운데 값 32,000만 원" in card["summary"][1]


def test_house_that_cannot_be_priced_still_checks_use(
    runner, openai, public, installation
):
    openai.answer = {**INFO, "house_type": "단독다가구", "area_m2": None}
    _, card = _card(runner, installation, "OO동 123-4 OO빌라 다가구, 전세 2억 9천")
    assert card["title"].startswith("⚪")
    assert "아파트, 연립" in card["summary"][1]
    assert "주용도는 주택" in card["summary"][2]
    assert [name for name, _ in public.calls] == ["addrLinkApi.do", "getBrTitleInfo"]


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("addresses", [], "한 곳으로"),
        ("trades", [], "거래가 부족"),
    ],
)
def test_not_enough_in_public_data_is_unknown(
    runner, public, installation, field, value, reason
):
    setattr(public, field, value)
    _, card = _card(runner, installation)
    assert card["title"].startswith("⚪")
    assert reason in card["summary"][1]


@pytest.mark.parametrize("approved", [[], ["19900101", "20200101"]])
def test_dong_step_without_one_built_year_is_unknown(
    runner, public, installation, approved
):
    public.trades = [public.trade(31000, jibun="9")] * 3
    public.approved = approved
    _, card = _card(runner, installation)
    assert card["title"].startswith("⚪")
    assert "건축연도" in card["summary"][1]


@pytest.mark.parametrize("jibun", ["123-4", "9"])  # 같은 지번, 동으로 넓히기
def test_ledger_outage_fails(session, runner, public, installation, jibun):
    public.trades = [public.trade(31000, jibun=jibun)] * 3
    public.ledger_broken = public.response("", 503)
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.FAILED
    assert [name for name, _ in public.calls].count("getBrTitleInfo") == 3
    assert _checks(session) == []


def test_ledger_second_page_outage_fails(
    session, monkeypatch, runner, public, installation
):
    get, pages = public.get, []

    def second_page_down(url, params, timeout):
        if not url.endswith("getBrTitleInfo"):
            return get(url, params=params, timeout=timeout)
        pages.append(params["pageNo"])
        if params["pageNo"] == 2:
            return public.response("", 503)
        first = get(url, params=params, timeout=timeout)
        more = first.text.replace("<totalCount>1<", "<totalCount>2<")
        return public.response(more)

    monkeypatch.setattr(public, "get", second_page_down)
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.FAILED
    assert pages == [1, 2, 2, 2]
    assert _checks(session) == []


@pytest.mark.parametrize("jibun", ["123-4", "9"])
def test_ledger_is_read_once(runner, public, installation, jibun):
    public.trades = [public.trade(31000, jibun=jibun)] * 3
    _card(runner, installation)
    assert [name for name, _ in public.calls].count("getBrTitleInfo") == 1


def test_months_are_saved_and_old_ones_read_again(
    session, runner, public, installation
):
    def months():
        return [ym for name, ym in public.calls if name.startswith("getRTMS")]

    _card(runner, installation)
    first = months()
    assert len(first) == len(set(first)) == 25

    public.calls.clear()
    _card(runner, installation, TEXT + " 두 번째")
    assert months() == []

    def age(days):
        public.calls.clear()
        session.execute(
            update(DogTradeMonth).values(fetched_at=func.now() - timedelta(days=days))
        )

    age(2)
    _card(runner, installation, TEXT + " 세 번째")
    assert months() == first[-3:]  # 최근 3개월만
    age(8)
    _card(runner, installation, TEXT + " 네 번째")
    assert months() == first


def test_public_data_outage_fails_without_leaking(
    session, runner, public, calendar, installation, caplog
):
    caplog.set_level(logging.DEBUG)
    public.broken = public.response("", 503)
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)

    run = get_run(session, run_id)
    assert (run.status, run.errors) == (S.FAILED, ["RetryableError"])
    assert len(public.calls) == 3 and calendar.events == {}
    for secret in (public.key, "123-4"):
        assert secret not in caplog.text


def test_paused_before_price_was_added(runner, calendar, installation):
    run_id, _ = _card(runner, installation)
    saved = runner.checkpointer.blobs  # 예전 코드가 저장한 상태처럼 verdict를 지운다
    for key in [key for key in saved if key[2] == "verdict"]:
        del saved[key]

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert "계산하지 못했어요" in event["description"]


UNCHECKED = "건물 용도를 확인하지 못했어요"
# 보증금 2억 9천에 견주는 매매가: 🔴, 🟡, 🟢, ⚪(거래 없음)
PRICES = {"🔴": 31000, "🟡": 38000, "🟢": 60000, "⚪": None}
USES = {
    "ok": [("공동주택", "다세대주택")],
    "mixed": [("공동주택", "다세대주택, 제2종근린생활시설")],
    "officetel": [("업무시설", "오피스텔")],
    "nonhousing": [("제2종근린생활시설", "사무소")],
    "unknown": [],  # 대장 0건
}


def _record_of(runner, installation):
    [record] = runner.agents["dog"].records(runner._load(installation)[1])
    return record


def _without_id(record):
    """기록 글. 무작위 ID에 "123-4" 같은 글자가 섞여 가끔 걸리지 않게 뺀다."""
    return str(replace(record, id=""))


@pytest.mark.parametrize(
    ("use", "grades"),  # 시세가 🔴 🟡 🟢 ⚪일 때의 종합 등급
    [
        ("ok", "🔴🟡🟢⚪"),
        ("mixed", "🔴🟡🟡🟡"),
        ("officetel", "🔴🟡🟡🟡"),
        ("nonhousing", "🔴🔴🔴🔴"),
        ("unknown", "🔴🟡🟡⚪"),
    ],
)
@pytest.mark.parametrize("column", range(4))
def test_price_and_use_make_one_grade(
    runner, public, calendar, installation, use, grades, column
):
    price = list(PRICES.values())[column]
    public.trades = [public.trade(price)] if price else []
    public.purposes = USES[use]
    run_id, card = _card(runner, installation)
    record = _record_of(runner, installation)

    assert card["title"].startswith(grades[column])
    assert record.status.startswith(grades[column])
    for shown in (str(card), str(record)):
        assert shown.count(UNCHECKED) == (use == "unknown")
        assert shown.count("법률 판단이 아니에요") == 1
        assert ("🟢 대신 🟡" in shown) is (use == "unknown" and column == 2)

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert grades[column] in event["title"]
    assert card["summary"][2] in event["description"]
    assert "123-4" not in event["title"] + event["description"] + _without_id(record)


def test_ledger_text_is_not_kept(session, runner, public, calendar, installation):
    public.purposes = [("공동주택", "햇살상가 123-4 010-1234-5678")]
    run_id, card = _card(runner, installation)
    record = _record_of(runner, installation)
    runner.decide(run_id, approved=True, by="user-1")

    [check] = _checks(session)
    [event] = calendar.events.values()
    shown = str([card, record, event, check.verdict]).encode() + _kept(runner)
    for secret in ("햇살상가", "010-1234-5678"):
        assert secret.encode() not in shown


@pytest.mark.parametrize("unknown", ["area_m2", "house_type"])
def test_use_is_checked_even_if_answer_is_unknown(
    runner, openai, public, installation, unknown
):
    public.purposes = USES["nonhousing"]
    text = "OO동 123-4 투룸 전세 2억 9천"
    missing = {"area_m2": None} if unknown == "area_m2" else {"house_type": "모름"}
    _ask(runner, installation, openai, text, **missing)
    while runner.questions(installation):
        _reply(runner, installation, "모르겠어요")
    [run_id] = runner.run_pending(installation)

    assert runner.card(run_id)["title"].startswith("🔴")


@pytest.mark.parametrize("use", ["ok", "nonhousing"])
def test_paused_before_use_was_checked(
    monkeypatch, runner, public, calendar, installation, use
):
    public.trades = [public.trade(60000)]
    public.purposes = USES[use]
    check = DogAgent._verdict

    def old_verdict(*args):
        verdict = check(*args)
        del verdict["use"]
        return verdict

    with monkeypatch.context() as m:  # 용도를 보기 전 코드로 멈춘 실행
        m.setattr(DogAgent, "_verdict", old_verdict)
        m.setattr("globee.agents.dog._shown", lambda g, v: (g, v))
        m.setattr("globee.agents.dog._use_note", lambda v: "")
        run_id, card = _card(runner, installation)
    assert card["title"].startswith("🟢")

    record = _record_of(runner, installation)
    assert record.status.startswith("🟡") and UNCHECKED in str(record.items)
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert event["title"] == "[전세] 🟡 주의 OO동 집보기"
    assert UNCHECKED in event["description"] and "🟢 대신 🟡" in event["description"]


def _checks(session):
    return session.scalars(select(DogCheck).order_by(DogCheck.checked_at)).all()


@pytest.mark.parametrize(
    ("price", "jibun", "grade", "ratio"),
    [
        (31000, "123-4", "🔴", 93.5),
        (38000, "123-4", "🟡", 76.3),
        (60000, "123-4", "🟢", 48.3),
        (31000, "999", "⚪", None),
    ],
)
def test_check_is_saved_for_every_grade(
    session, runner, public, installation, price, jibun, grade, ratio
):
    public.trades = [public.trade(price, jibun=jibun)]
    run_id, _ = _card(runner, installation)

    [check] = _checks(session)
    assert (check.run_id, check.installation_id) == (run_id, installation)
    assert check.listing_id == session.scalar(select(DogListing.id))
    assert check.grade.startswith(grade) and check.ratio == ratio
    assert check.info["address"] == "OO동 123-4"
    if ratio is None:
        assert "부족" in check.verdict["reason"]
    else:
        assert check.verdict["price"] == price and check.verdict["count"] == 1
        assert check.verdict["low"] < ratio < check.verdict["high"]


def test_check_stays_after_reject_without_raw_text(session, runner, installation):
    run_id, _ = _card(runner, installation, TEXT + " 햇살 가득 010-1234-5678")
    runner.decide(run_id, approved=False, by="user-1")

    [check] = _checks(session)
    saved = json.dumps([check.info, check.verdict], ensure_ascii=False)
    for secret in ("햇살", "1234-5678", "OO빌라"):
        assert secret not in saved


def test_rerun_adds_a_row_and_same_run_keeps_one(session, runner, installation):
    run_id, _ = _card(runner, installation)
    # 저장한 뒤 체크포인트 전에 꺼져 노드가 다시 도는 경우
    agent = runner.agents["dog"]
    item = {"business_key": listing_key(TEXT), "attempt": 1}
    agent_ctx = runner._load(installation)[1]
    agent._save_check(
        agent_ctx, item, grade="⚪ 근거 부족", ratio=None, info={}, verdict={}
    )
    [check] = _checks(session)
    assert (check.run_id, check.grade) == (run_id, "⚪ 근거 부족")

    _set_saved_start(runner, datetime(2020, 1, 1, tzinfo=SEOUL))
    assert runner.decide(run_id, approved=True, by="user-1") == S.FAILED
    second, _ = _card(runner, installation)
    assert {c.run_id for c in _checks(session)} == {run_id, second}


@pytest.mark.parametrize(
    "change", [{"monthly_rent_manwon": 50}, {"deposit_manwon": None}]
)
def test_skipped_listing_has_no_check(session, runner, openai, installation, change):
    openai.answer = {**INFO, **change}
    runner.submit(installation, {"text": TEXT + " 월세 50"})
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.SKIPPED
    assert _checks(session) == []


def test_failed_judging_has_no_check(session, runner, public, installation):
    public.broken = public.response("", 503)
    runner.submit(installation, {"text": TEXT})
    runner.run_pending(installation)

    assert _checks(session) == []


def test_deleting_listing_is_not_blocked(session, runner, installation):
    _card(runner, installation)
    session.execute(update(DogListing).values(raw_text=""))
    session.execute(delete(DogListing))

    assert _checks(session) == []


def test_only_new_sql_is_applied_to_existing_db(session):
    session.execute(text("drop table dog_checks"))
    session.execute(
        text(
            "delete from schema_migrations where name = 'agents/dog/sql/004_dog_checks.sql'"
        )
    )

    assert migrate(session.connection()) == ["agents/dog/sql/004_dog_checks.sql"]


def expired_run(session, runner, installation):
    runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    session.execute(update(Approval).values(expires_at=func.now()))
    assert runner.expire_approvals() == [run_id]
    return run_id


def test_expired_listing_is_run_again(session, runner, calendar, installation):
    second = runner.retry(expired_run(session, runner, installation))

    assert get_run(session, second).status == S.WAITING_APPROVAL
    assert calendar.events == {}


def test_deleted_listing_is_not_run_again(session, runner, calendar, installation):
    first = expired_run(session, runner, installation)
    session.execute(delete(DogListing))

    second = get_run(session, runner.retry(first))

    # 글이 없으면 승인 카드까지 가지 않는다
    assert (second.status, second.errors) == (S.FAILED, ["RejectedError"])
    assert calendar.events == {}


def test_records_show_latest_check_per_listing(session, runner, installation):
    first, _ = _card(runner, installation, TEXT + " 햇살 010-1234-5678")
    runner.decide(first, approved=False, by="user-1")
    second, _ = _card(runner, installation, TEXT + " 두 번째")
    _set_saved_start(runner, datetime(2020, 1, 1, tzinfo=SEOUL))
    runner.decide(second, approved=True, by="user-1")  # FAILED
    again, _ = _card(runner, installation, TEXT + " 두 번째")
    # 시험은 한 트랜잭션이라 시각이 같다. 마지막 검사를 뒤로 민다
    session.execute(
        update(DogCheck)
        .where(DogCheck.run_id == again)
        .values(checked_at=func.now() + timedelta(seconds=1))
    )

    workspace = session.scalar(select(AgentInstallation.workspace_id))
    found, failed = runner.records(workspace)

    assert failed == []
    assert {record["id"] for record in found} == {
        str(check.listing_id) for check in _checks(session)
    }
    assert found[0]["title"] == "OO동 · 전세 29,000만 원"
    assert found[0]["status"] == "🔴 위험"
    assert found[0]["summary"] == "전세가율 93.5% (참고용)"
    assert "법률 판단이 아니에요" in found[0]["items"][-1]
    shown = str(found)
    for secret in ("123-4", "햇살", "1234-5678", "OO빌라"):
        assert secret not in shown


def test_records_of_other_globe_are_not_shown(runner, install):
    mine, other = install(agent="dog"), install("other", agent="dog")
    _card(runner, mine)

    assert len(runner.agents["dog"].records(runner._load(mine)[1])) == 1
    assert runner.agents["dog"].records(runner._load(other)[1]) == []


def test_records_count_listings_not_runs(session, runner, installation, monkeypatch):
    monkeypatch.setenv("GLOBE_OWNER_IDS", "user-1")  # 하루 AI 제한 없이 51건
    for n in range(51):
        runner.submit(installation, {"text": f"{TEXT} {n}번"})
    runner.run_pending(installation)
    agent = runner.agents["dog"]

    assert len(agent.records(runner._load(installation)[1])) == 50


def test_record_of_unknown_has_reason(session, runner, public, installation):
    public.trades = []
    _card(runner, installation)
    [record] = runner.agents["dog"].records(runner._load(installation)[1])

    assert record.status.startswith("⚪") and "부족" in record.items[0]


def _ask(runner, installation, openai, text, **change):
    """글을 넣고 실행한 뒤 (실행 ID, 질문 목록)."""
    openai.answer = {**INFO, "building_name": None, **change}
    runner.submit(installation, {"text": text})
    [run_id] = runner.run_pending(installation)
    return run_id, runner.questions(installation)


def _reply(runner, installation, answer):
    [asked] = runner.questions(installation)
    runner.submit(installation, {"question": asked.id, "answer": answer})


BARE = "투룸 전세"  # LLM이 아래에서 비우는 값은 글에도 없다
NOTHING_BUT_DEPOSIT = dict(address=None, area_m2=None, house_type=None, floor=None)


def test_answers_are_collected_then_checked_once(
    session, runner, openai, calendar, installation
):
    text = "투룸 전세 2억 9천 햇살 010-1234-5678"
    first, [asked] = _ask(runner, installation, openai, text, **NOTHING_BUT_DEPOSIT)
    assert get_run(session, first).status == S.SKIPPED
    assert "번지" in asked.title and "햇살" not in asked.title

    _reply(runner, installation, "OO동 123-4")
    assert runner.run_pending(installation) == []  # 다 모이기 전에는 실행하지 않는다
    _reply(runner, installation, "빌라")
    _reply(runner, installation, "49㎡")
    assert runner.questions(installation) == []
    [run_id] = runner.run_pending(installation)

    card = runner.card(run_id)
    assert card["title"] == "🔴 위험 · OO동 · 전세 29,000만 원"
    assert card["summary"][0] == (
        "읽은 값: 주소 OO동 123-4(직접 입력) · 보증금 29,000만 원"
        " · 전용면적 49㎡(직접 입력) · 층 모름 · 집 종류 빌라(직접 입력)"
    )
    assert len(openai.sent) == 1  # 다시 읽지 않는다
    assert get_run(session, run_id).attempt == 2
    [record] = runner.agents["dog"].records(runner._load(installation)[1])
    assert record.items[-2] == "직접 입력: 주소, 집 종류, 전용면적"
    assert "123-4" not in _without_id(record)
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [event] = calendar.events.values()
    assert "123-4" not in event["title"] + event["description"]


@pytest.mark.parametrize(
    ("text", "change", "reason", "asked_after"),
    [
        ("OO동 전세 2억 9천 빌라 전용 49", {"address": "OO동"}, "번지를 몰라", 0),
        ("OO동 123-4 투룸 전세 2억 9천", {"house_type": "모름"}, "집 종류를 몰라", 0),
        ("OO동 123-4 빌라 49㎡ 전세 2억 9천", {"area_m2": None}, "전용면적을 몰라", 0),
    ],
)
def test_dont_know_ends_as_unknown(
    runner, openai, public, installation, text, change, reason, asked_after
):
    _ask(runner, installation, openai, text, **change)
    _reply(runner, installation, "모르겠어요")
    assert len(runner.questions(installation)) == asked_after
    [run_id] = runner.run_pending(installation)

    card = runner.card(run_id)
    assert card["title"].startswith("⚪") and reason in card["summary"][1]
    # 번지를 모르면 아무것도 부르지 않고, 알면 주소와 대장만 본다
    looked = [] if "번지를" in reason else ["addrLinkApi.do", "getBrTitleInfo"]
    assert [name for name, _ in public.calls] == looked


def test_unknown_deposit_is_not_checked(session, runner, openai, installation):
    _ask(runner, installation, openai, "OO동 123-4 빌라 전세", deposit_manwon=None)
    _reply(runner, installation, "모르겠어요")

    assert runner.questions(installation) == []
    assert runner.run_pending(installation) == []
    assert _checks(session) == []


@pytest.mark.parametrize("days", [5, None])
def test_sending_again_asks_unknown_deposit_again(runner, openai, installation, days):
    text = "OO동 123-4 OO빌라 3층, 전용 49㎡, 전세"
    now = datetime.now(SEOUL).replace(microsecond=0)
    openai.answer = {**INFO, "building_name": None, "deposit_manwon": None}
    old = now + timedelta(days=2)
    runner.submit(installation, {"text": text, "visit_at": old.isoformat()})
    runner.run_pending(installation)
    [first] = runner.questions(installation)
    _reply(runner, installation, "모르겠어요")

    new = now + timedelta(days=days) if days else None
    runner.submit(installation, {"text": text, "visit_at": new and new.isoformat()})

    [again] = runner.questions(installation)
    assert again.id != first.id
    _reply(runner, installation, "29000")
    [run_id] = runner.run_pending(installation)
    card = runner.card(run_id)
    assert card["title"].startswith("🔴")
    expected = new or visit_time(now, None)  # 비웠으면 기본 시각
    assert f"{expected:%Y-%m-%d %H:%M}" in card["planned"][0]


def test_invented_area_is_asked_not_used(session, runner, openai, public, installation):
    text = "OO동 123-4 OO빌라 3층, 전세 2억 9천"
    run_id, [asked] = _ask(runner, installation, openai, text)  # LLM은 49라고 답한다

    assert get_run(session, run_id).status == S.SKIPPED
    assert "전용면적" in asked.title
    assert public.calls == []


def test_wrong_and_old_answers_change_nothing(runner, openai, installation):
    text = "OO동 123-4 투룸 전세 2억 9천"
    _, [asked] = _ask(
        runner, installation, openai, text, house_type="모름", area_m2=None
    )

    for answer, message in (
        ("주택", "골라 주세요"),
        (" ", "1자 이상"),
        (3, "1자 이상"),
    ):
        with pytest.raises(InvalidInput, match=message):
            runner.submit(installation, {"question": asked.id, "answer": answer})
    assert runner.questions(installation) == [asked]

    same = {"question": asked.id, "answer": "빌라"}
    runner.submit(installation, same)
    for payload in (same, {**same, "question": "x"}, {**same, "question": None}):
        with pytest.raises(InvalidInput, match="지금 묻는"):
            runner.submit(installation, payload)
    [following] = runner.questions(installation)
    assert following.id != asked.id


def test_answer_from_other_installation_is_refused(runner, openai, install):
    mine, other = install(agent="dog"), install("남의 집", agent="dog")
    _, [asked] = _ask(runner, mine, openai, "OO동 123-4 전세 2억 9천", area_m2=None)

    with pytest.raises(InvalidInput):
        runner.submit(other, {"question": asked.id, "answer": "49㎡"})
    assert runner.questions(other) == []


@pytest.mark.parametrize(
    "change",
    [
        {"monthly_rent_manwon": 50, "area_m2": None},
        {**NOTHING_BUT_DEPOSIT, "deposit_manwon": None},  # 급매 연락주세요
    ],
)
def test_rent_and_non_listing_are_not_asked(runner, openai, installation, change):
    _, asked = _ask(runner, installation, openai, "급매 연락주세요 월세 50", **change)

    assert asked == []


def test_amount_in_korean_words_is_asked(runner, openai, installation):
    _, [asked] = _ask(
        runner,
        installation,
        openai,
        "OO동 123-4 빌라 전용 49 전세 이억",
        deposit_manwon=None,
    )
    assert "보증금" in asked.title and asked.options == {}


def test_retry_button_and_resubmit_do_not_collide(
    session, runner, openai, public, installation
):
    text = "OO동 123-4 빌라 전세 2억 9천"
    _ask(runner, installation, openai, text, area_m2=None)
    listing = runner.submit(installation, {"text": text})  # 묻는 중에 다시 넣기
    assert runner.run_pending(installation) == []

    _reply(runner, installation, "49㎡")
    public.broken = public.response("", 503)
    [failed] = runner.run_pending(installation)
    assert get_run(session, failed).status == S.FAILED
    public.broken = None
    again = runner.retry(failed)  # "다시 실행" 버튼
    assert get_run(session, again).attempt == 3
    assert runner.card(again)["title"].startswith("🔴")
    assert runner.submit(installation, {"text": text}) == listing
    assert runner.run_pending(installation) == []
    assert len(openai.sent) == 1


def test_answer_after_visit_time_passed_uses_default(
    session, runner, openai, installation
):
    openai.answer = {**INFO, "building_name": None, "area_m2": None}
    soon = (datetime.now(SEOUL) + timedelta(days=3)).isoformat()
    runner.submit(
        installation, {"text": "OO동 123-4 빌라 전세 2억 9천", "visit_at": soon}
    )
    runner.run_pending(installation)
    past = datetime(2020, 1, 1, tzinfo=SEOUL)
    session.execute(update(DogListing).values(visit_at=past))

    _reply(runner, installation, "49㎡")
    [run_id] = runner.run_pending(installation)

    assert get_run(session, run_id).status == S.WAITING_APPROVAL


@pytest.mark.parametrize("approved", [["20160315"], []])  # 대장을 읽음, 못 읽음
def test_card_and_record_say_violation_is_not_checked(
    runner, public, installation, approved
):
    public.approved = approved
    _, card = _card(runner, installation)
    [record] = runner.agents["dog"].records(runner._load(installation)[1])

    said = "위반건축물 여부는 확인하지 않았어요."
    assert said in card["summary"][2]
    assert any(said in item for item in record.items)


def _approve(runner, installation):
    run_id, card = _card(runner, installation)
    return card, runner.decide(run_id, approved=True, by="user-1")


def test_approval_makes_event_and_task(runner, calendar, todo, installation):
    run_id, card = _card(runner, installation)
    assert calendar.events == {} and todo.tasks == {}
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED

    [event], [task] = calendar.events.values(), todo.tasks.values()
    assert task["title"] == "[집보기 확인] OO동"
    assert task["due"] == event["start"] and task["priority"] == 4
    # 카드에서 본 것과 만든 것이 같다
    assert task["title"] in card["planned"][-2]
    assert card["planned"][-1] == "할 일 내용\n" + task["description"]
    assert task["description"].startswith("판정: 🔴 위험 (전세가율 93.5%)")
    assert "계약금 보내기 전에" in task["description"]
    assert "서류상 주택인지" not in task["description"]
    for secret in ("123-4", "OO빌라", "투룸"):
        assert secret not in str(task)


@pytest.mark.parametrize(
    ("trades", "purposes", "priority", "added"),
    [
        (60000, "ok", 2, []),  # 🟢
        (60000, "mixed", 3, ["서류상 주택인지"]),
        (None, "unknown", 2, ["서류상 주택인지", "다른 자료 찾기"]),
    ],
)
def test_task_follows_grade_and_use(
    runner, public, todo, installation, trades, purposes, priority, added
):
    public.trades = [public.trade(trades)] if trades else []
    public.purposes = USES[purposes]
    assert _approve(runner, installation)[1] == S.SUCCEEDED

    [task] = todo.tasks.values()
    assert task["priority"] == priority
    for extra in ("서류상 주택인지", "다른 자료 찾기", "전문가와 상담"):
        assert (extra in task["description"]) is (extra in added)


def test_reject_makes_no_task(runner, calendar, todo, installation):
    run_id, _ = _card(runner, installation)
    assert runner.decide(run_id, approved=False, by="user-1") == S.REJECTED
    assert calendar.events == {} and todo.tasks == {}


@pytest.mark.parametrize(
    ("fail", "status", "events"),
    [("거절", S.COMPENSATED, 0), ("모름", S.MANUAL_REQUIRED, 1)],
)
def test_task_failure(runner, calendar, todo, installation, fail, status, events):
    todo.fail = fail
    assert _approve(runner, installation)[1] == status
    assert len(calendar.events) == events and todo.tasks == {}


def test_event_that_cannot_be_removed_needs_a_person(
    monkeypatch, runner, calendar, todo, installation
):
    make = calendar.create_event_action

    def stuck():
        action = make()

        def refuse(external_id):
            raise RejectedError("삭제 거절")

        action.undo = refuse
        return action

    monkeypatch.setattr(calendar, "create_event_action", stuck)
    todo.fail = "거절"
    assert _approve(runner, installation)[1] == S.MANUAL_REQUIRED
    assert len(calendar.events) == 1 and todo.tasks == {}


def test_paused_before_task_was_added(runner, calendar, todo, installation):
    run_id, _ = _card(runner, installation)
    saved = runner.checkpointer.blobs  # 예전 코드가 저장한 상태처럼 todo를 지운다
    for key in [key for key in saved if key[2] == "todo"]:
        del saved[key]

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    assert len(calendar.events) == 1 and todo.tasks == {}


def _without_token(monkeypatch, runner):
    monkeypatch.delenv("TODOIST_TOKEN", raising=False)
    monkeypatch.setattr(runner.agents["dog"], "todoist", open_todoist)


@pytest.mark.parametrize("token", [None, "", "  "])
def test_without_todoist_token_only_the_event_is_made(
    monkeypatch, runner, calendar, todo, installation, token
):
    _without_token(monkeypatch, runner)
    if token is not None:
        monkeypatch.setenv("TODOIST_TOKEN", token)
    card, status = _approve(runner, installation)

    assert "Todoist" not in str(card["planned"])
    assert status == S.SUCCEEDED
    assert len(calendar.events) == 1 and todo.tasks == {}


def test_token_removed_after_card_fails_before_writing(
    monkeypatch, runner, calendar, todo, installation
):
    run_id, _ = _card(runner, installation)  # 카드는 할 일도 만든다고 했다
    monkeypatch.delenv("TODOIST_TOKEN", raising=False)
    monkeypatch.setattr(runner.agents["dog"], "todoist", open_todoist)

    assert runner.decide(run_id, approved=True, by="user-1") == S.FAILED
    assert calendar.events == {} and todo.tasks == {}


@pytest.mark.parametrize(
    "text",
    [
        "https://a.com/1",
        " (http://a.com/1?q=2), <https://b.com>\n\n· www.c.com ",
        "HTTPS://A.COM/1\nWWW.B.COM",
        "naver.me/xAbC12",
        "m.land.naver.com/article/info/1?q=2\nNAVER.ME/b",
    ],
)
def test_link_only_is_refused(session, runner, installation, text):
    with pytest.raises(InvalidInput, match="링크는 열지 않아요"):
        runner.submit(installation, {"text": text})
    assert session.scalar(select(func.count()).select_from(DogListing)) == 0


@pytest.mark.parametrize(
    "text",
    [
        f"{TEXT} https://a.com/1",
        "https://a.com/1보증금 2억",
        "www.a.com\n2억",
        "www.a.com/매",
        "naver.me/xAbC12 전세 2억 9천",
        "OO동 123-4",
        "3/5",
        "2.5/49.9",
        "B1/B2",
    ],
)
def test_link_with_listing_text_is_accepted_unchanged(
    session, runner, installation, text
):
    runner.submit(installation, {"text": text})

    saved = session.scalars(select(DogListing)).one()
    assert raw_text(saved.raw_text_enc, saved.raw_text) == text
    assert saved.business_key == listing_key(text)


def test_card_warns_when_a_deleted_listing_was_approved_before(
    session, runner, calendar, installation
):
    run_id, card = _card(runner, installation)
    assert not any("전에 승인한" in line for line in card["planned"])
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    listing = session.scalars(select(DogListing.id)).one()
    runner.submit(installation, {"action": "delete", "listing": str(listing)})

    _, card = _card(runner, installation)
    assert any("전에 승인한" in line for line in card["planned"])
