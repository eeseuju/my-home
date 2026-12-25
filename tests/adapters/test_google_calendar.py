"""진짜 구글 대신 메모리에 일정을 저장하는 가짜 구글로 시험한다."""

import json
from datetime import datetime

import pytest
from requests import ConnectTimeout, ReadTimeout, Response

from globee.adapters.google_calendar import EventOverlap, GoogleCalendar, event_id
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError
from globee.core.toolcalls import collect_calls, summaries

CALENDAR = "test@group.calendar.google.com"
DATA = {
    "title": "집보기",
    "start": "2026-12-26T11:00:00",
    "end": "2026-12-26T12:00:00",
}
SEND_ONLY = {**DATA, "allow_overlap": True}  # 겹침 확인 없이 보내기만 한다


def answer(status, body=None):
    response = Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


class FakeGoogle:
    def __init__(self):
        self.events = {}
        self.free_busy = {"busy": []}  # 바쁜 시간을 물으면 돌려줄 답
        self.asked = None  # 바쁜 시간을 물을 때 받은 내용
        self.sent = []  # 보낸 요청 종류
        self.faults = []  # 다음 요청부터 차례로 낼 문제. None이면 정상

    def request(self, method, url, timeout, json=None):
        self.sent.append(method)
        fault = self.faults.pop(0) if self.faults else None
        if isinstance(fault, int):
            return answer(fault)
        if fault is ConnectTimeout:  # 구글에 닿지 못했다
            raise fault
        response = self.handle(method, url.rsplit("/", 1)[-1], json)
        if fault:  # 구글은 처리했는데 응답이 끊겼다
            raise fault
        return response

    def handle(self, method, external_id, body):
        if external_id == "freeBusy":
            self.asked = body
            return answer(200, {"calendars": {CALENDAR: self.free_busy}})
        if method == "POST":
            if body["id"] in self.events:
                return answer(409)
            self.events[body["id"]] = {**body, "status": "confirmed"}
            return answer(200, self.events[body["id"]])
        event = self.events.get(external_id)
        if event is None:
            return answer(404)
        if method == "DELETE":
            if event["status"] == "cancelled":
                return answer(410)
            event["status"] = "cancelled"
            return answer(204)
        return answer(200, event)


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def calendar(google):
    return GoogleCalendar(google, CALENDAR)


def test_create_find_and_undo(google, calendar):
    action = calendar.create_event_action()
    assert action.find_existing("run-1") is None

    external_id = action.do(DATA, "run-1")
    assert action.find_existing("run-1") == external_id
    assert action.verify(external_id)
    assert google.events[external_id]["start"] == {
        "dateTime": "2026-12-26T11:00:00",
        "timeZone": "Asia/Seoul",
    }

    action.undo(external_id)
    assert not action.verify(external_id)
    action.undo(external_id)  # 이미 지워졌어도 성공이다


def test_place_is_saved(google, calendar):
    made = calendar.create({**DATA, "location": "명동"}, "run-1")
    assert google.events[made]["location"] == "명동"


def test_event_id_follows_google_rules():
    assert event_id("run-1") == event_id("run-1")
    assert event_id("run-1") != event_id("run-1:2")
    assert set(event_id("run-1")) <= set("0123456789abcdefghijklmnopqrstuv")


def test_lost_answer_does_not_make_two(google, calendar):
    google.faults = [ReadTimeout]

    assert calendar.create(SEND_ONLY, "run-1") == event_id("run-1")
    assert google.sent == ["POST", "GET"]  # 다시 만들지 않고 조회만 했다


def test_not_delivered_is_sent_once_more(google, calendar):
    google.faults = [ConnectTimeout]

    calendar.create(SEND_ONLY, "run-1")
    assert google.sent == ["POST", "GET", "POST"]
    assert len(google.events) == 1


def test_gives_up_after_second_try(google, calendar):
    google.faults = [503, None, 503, None]

    with pytest.raises(ResultUnknownError):
        calendar.create(SEND_ONLY, "run-1")
    assert google.sent.count("POST") == 2


def test_refused_after_lost_request_is_unknown(google, calendar):
    google.faults = [ConnectTimeout, None, 403]

    with pytest.raises(ResultUnknownError):
        calendar.create(SEND_ONLY, "run-1")


def test_cannot_look_up_is_not_missing(google, calendar):
    google.faults = [ReadTimeout, 500, 429]

    with pytest.raises(LookupUnavailable):
        calendar.find("run-1")
    assert google.sent == ["GET"] * 3


@pytest.mark.parametrize("status", [401, 403])
def test_no_permission(google, calendar, status):
    google.faults = [status, status, status]

    with pytest.raises(RejectedError):
        calendar.create(SEND_ONLY, "run-1")
    with pytest.raises(LookupUnavailable):
        calendar.get("a")
    with pytest.raises(RejectedError):
        calendar.delete("a")
    assert google.events == {}


def test_deleted_event_is_not_reported_as_made(calendar):
    calendar.delete(calendar.create(DATA, "run-1"))

    with pytest.raises(RejectedError):
        calendar.create(DATA, "run-1")


START = datetime.fromisoformat("2026-12-26T09:00:00+09:00")
END = datetime.fromisoformat("2026-12-26T18:00:00+09:00")


def test_busy_times(google, calendar):
    google.free_busy = {
        "busy": [
            {"start": "2026-12-26T11:00:00+09:00", "end": "2026-12-26T12:30:00+09:00"}
        ]
    }

    [(start, end)] = calendar.busy(START, END)
    assert start == datetime.fromisoformat("2026-12-26T11:00:00+09:00")
    assert end == datetime.fromisoformat("2026-12-26T12:30:00+09:00")
    assert google.asked["timeMin"] == "2026-12-26T09:00:00+09:00"
    assert google.asked["timeMax"] == "2026-12-26T18:00:00+09:00"


def test_nothing_busy(google, calendar):
    google.free_busy = {"busy": []}

    assert calendar.busy(START, END) == []


def test_hidden_calendar_is_not_free(google, calendar):
    google.free_busy = {"errors": [{"reason": "notFound"}], "busy": []}

    with pytest.raises(LookupUnavailable):
        calendar.busy(START, END)


@pytest.mark.parametrize("faults", [[ReadTimeout, 500, 429], [403]])
def test_failed_lookup_is_not_free(google, calendar, faults):
    google.free_busy = {"busy": []}
    google.faults = faults

    with pytest.raises(LookupUnavailable):
        calendar.busy(START, END)


TAKEN = {
    "busy": [{"start": "2026-12-26T11:30:00+09:00", "end": "2026-12-26T12:30:00+09:00"}]
}


def test_taken_time_is_refused(google, calendar):
    google.free_busy = TAKEN

    with pytest.raises(EventOverlap):
        calendar.create(DATA, "run-1")
    assert google.events == {}
    assert google.asked["timeMin"] == "2026-12-26T11:00:00+09:00"
    assert google.asked["timeMax"] == "2026-12-26T12:00:00+09:00"


def test_overlap_is_made_when_person_allows(google, calendar):
    google.free_busy = TAKEN

    assert calendar.create(SEND_ONLY, "run-1") in google.events


def test_nothing_is_made_when_overlap_is_unknown(google, calendar):
    google.faults = [ReadTimeout, 500, 429]

    with pytest.raises(RejectedError):
        calendar.create(DATA, "run-1")
    assert google.events == {}


@pytest.mark.parametrize("fault", [ConnectTimeout, ReadTimeout, 429, 500, 503])
def test_short_failure_is_read_again_after_a_wait(google, calendar, waits, fault):
    google.faults = [fault]

    assert calendar.find("run-1") is None
    assert google.sent == ["GET"] * 2 and waits == [1]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_clear_answer_is_not_read_again(google, calendar, waits, status):
    google.faults = [status]

    with pytest.raises(LookupUnavailable):
        calendar.busy(START, END)
    assert google.sent == ["POST"] and waits == []


ALL_DAY = {"title": "휴가", "start": "2026-12-26", "end": "2026-12-27"}


def test_all_day_event_is_made_found_and_undone(google, calendar):
    action = calendar.create_event_action()

    external_id = action.do(ALL_DAY, "run-1")

    sent = google.events[external_id]
    assert sent["start"] == {"date": "2026-12-26"}
    assert sent["end"] == {"date": "2026-12-27"}
    assert sent["transparency"] == "transparent"
    assert action.find_existing("run-1") == external_id and action.verify(external_id)
    action.undo(external_id)
    assert not action.verify(external_id) and action.find_existing("run-1") is None


def test_timed_event_is_sent_as_before(google, calendar):
    sent = google.events[calendar.create(DATA, "run-1")]

    assert sent["start"] == {"dateTime": DATA["start"], "timeZone": "Asia/Seoul"}
    assert sent["end"] == {"dateTime": DATA["end"], "timeZone": "Asia/Seoul"}
    assert "transparency" not in sent
    assert google.asked["timeMin"] == "2026-12-26T11:00:00+09:00"
    assert google.asked["timeMax"] == "2026-12-26T12:00:00+09:00"


def test_all_day_event_is_made_on_a_busy_day(google, calendar):
    google.free_busy = TAKEN

    assert calendar.create(ALL_DAY, "run-1")
    assert google.asked is None and google.sent == ["POST"]  # 겹침을 묻지 않는다


@pytest.mark.parametrize(
    "times",
    [
        {"end": DATA["end"]},
        {"start": DATA["start"]},
        {"end": None},
        {"end": "2026-12-26"},  # 끝나는 날은 포함되지 않아 하루도 안 된다
        {"end": "2026-12-25"},
        {"start": "2026-02-30"},
    ],
)
def test_bad_all_day_times_are_not_sent(google, calendar, times):
    with pytest.raises(RejectedError):
        calendar.create({**ALL_DAY, **times}, "run-1")
    assert google.sent == []


def test_reads_for_a_decision_are_counted(google, calendar):
    with collect_calls() as box:
        calendar.busy(START, END)
        with pytest.raises(LookupUnavailable):
            calendar.events(START, END)  # 가짜 구글은 목록을 모른다
        calendar.find("run-1")  # 실행기가 따로 남기는 호출은 세지 않는다
        calendar.event("abc12")  # 가짜 구글에 없는 일정

    assert [(row["tool"], row["calls"]) for row in summaries(box)] == [
        ("calendar.busy", 1),
        ("calendar.events", 1),
        ("calendar.event", 1),
    ]
