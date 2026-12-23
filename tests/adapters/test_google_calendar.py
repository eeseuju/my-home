"""진짜 구글 대신 메모리에 일정을 저장하는 가짜 구글로 시험한다."""

import json

import pytest
from requests import ConnectTimeout, ReadTimeout, Response

from globee.adapters.google_calendar import GoogleCalendar, event_id
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError

DATA = {
    "title": "집보기",
    "start": "2026-12-26T11:00:00",
    "end": "2026-12-26T12:00:00",
}


def answer(status, body=None):
    response = Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


class FakeGoogle:
    def __init__(self):
        self.events = {}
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
    return GoogleCalendar(google, "test@group.calendar.google.com")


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


def test_event_id_follows_google_rules():
    assert event_id("run-1") == event_id("run-1")
    assert event_id("run-1") != event_id("run-1:2")
    assert set(event_id("run-1")) <= set("0123456789abcdefghijklmnopqrstuv")


def test_lost_answer_does_not_make_two(google, calendar):
    google.faults = [ReadTimeout]

    assert calendar.create(DATA, "run-1") == event_id("run-1")
    assert google.sent == ["POST", "GET"]  # 다시 만들지 않고 조회만 했다


def test_not_delivered_is_sent_once_more(google, calendar):
    google.faults = [ConnectTimeout]

    calendar.create(DATA, "run-1")
    assert google.sent == ["POST", "GET", "POST"]
    assert len(google.events) == 1


def test_gives_up_after_second_try(google, calendar):
    google.faults = [503, None, 503, None]

    with pytest.raises(ResultUnknownError):
        calendar.create(DATA, "run-1")
    assert google.sent.count("POST") == 2


def test_cannot_look_up_is_not_missing(google, calendar):
    google.faults = [ReadTimeout, 500, 429]

    with pytest.raises(LookupUnavailable):
        calendar.find("run-1")
    assert google.sent == ["GET"] * 3


@pytest.mark.parametrize("status", [401, 403])
def test_no_permission(google, calendar, status):
    google.faults = [status, status, status]

    with pytest.raises(RejectedError):
        calendar.create(DATA, "run-1")
    with pytest.raises(LookupUnavailable):
        calendar.get("a")
    with pytest.raises(RejectedError):
        calendar.delete("a")
    assert google.events == {}


def test_deleted_event_is_not_reported_as_made(calendar):
    calendar.delete(calendar.create(DATA, "run-1"))

    with pytest.raises(RejectedError):
        calendar.create(DATA, "run-1")
