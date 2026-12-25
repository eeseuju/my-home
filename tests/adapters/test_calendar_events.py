"""일정 목록 읽기와 고치기를 메모리에 저장하는 가짜 구글로 시험한다."""

import copy
import json
from datetime import datetime, timedelta
from urllib.parse import unquote

import pytest
from requests import ConnectTimeout, ReadTimeout, Response

from globee.adapters.google_calendar import EventOverlap, GoogleCalendar
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError

SEOUL_9 = datetime.fromisoformat("2026-12-26T09:00:00+09:00")
SEOUL_18 = datetime.fromisoformat("2026-12-26T18:00:00+09:00")
RUN = "run-1"
CHANGE = {
    "event_id": "meet",
    "title": "모임 (장소 변경)",
    "start": "2026-12-26T14:00:00+09:00",
    "end": "2026-12-26T15:00:00+09:00",
}


def answer(status, body=None):
    response = Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


def timed(event_id, title, start, end, **more):
    return {
        "id": event_id,
        "summary": title,
        "status": "confirmed",
        "start": {"dateTime": f"2026-12-26T{start}:00+09:00"},
        "end": {"dateTime": f"2026-12-26T{end}:00+09:00"},
        **more,
    }


class FakeGoogle:
    def __init__(self):
        self.events = {}
        self.version = 0
        self.page_size = 2500
        self.sent = []
        self.listed = []  # 목록을 물을 때 받은 params
        self.faults = []  # 다음 요청부터 차례로 낼 문제. None이면 정상
        self.before_put = lambda: None
        self.add(timed("meet", "모임", "11:00", "12:00", description="메모"))

    def add(self, event):
        self.version += 1
        self.events[event["id"]] = {**event, "etag": f'"{self.version}"'}

    def edit(self, event_id, **changes):
        """사람이 캘린더에서 직접 고친다."""
        self.add({**self.events[event_id], **changes})

    def request(self, method, url, timeout, params=None, json=None, headers=None):
        self.sent.append(method)
        fault = self.faults.pop(0) if self.faults else None
        if isinstance(fault, int):
            return answer(fault)
        if fault is ConnectTimeout:
            raise fault
        response = self.handle(method, url, params, copy.deepcopy(json), headers)
        if fault:  # 구글은 처리했는데 응답이 끊겼다
            raise fault
        return response

    def handle(self, method, url, params, body, headers):
        last = unquote(url.split("#")[0].rsplit("/", 1)[-1])  # 실제로도 # 뒤는 버린다
        if last == "events":
            self.listed.append(params)
            found = list(self.events.values())
            if wanted := params.get("privateExtendedProperty"):
                key, value = wanted.split("=", 1)
                found = [
                    e
                    for e in found
                    if e.get("extendedProperties", {}).get("private", {}).get(key)
                    == value
                ]
            else:
                found = [e for e in found if _overlaps(e, params)]
            start = int(params.get("pageToken", 0))
            end = start + self.page_size
            page = {"items": copy.deepcopy(found[start:end])}
            if end < len(found):
                page["nextPageToken"] = str(end)
            return answer(200, page)
        if last not in self.events:
            return answer(404)
        if method == "PUT":
            assert params == {"supportsAttachments": "true", "conferenceDataVersion": 1}
            self.before_put()
            if headers["If-Match"] != self.events[last]["etag"]:
                return answer(412)
            self.add(body)
        return answer(200, copy.deepcopy(self.events[last]))


def _overlaps(event, params):
    def at(value):
        text = value.get("dateTime") or value["date"] + "T00:00:00+09:00"
        return datetime.fromisoformat(text)

    return at(event["end"]) > datetime.fromisoformat(params["timeMin"]) and at(
        event["start"]
    ) < datetime.fromisoformat(params["timeMax"])


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def calendar(google):
    return GoogleCalendar(google, "test@group.calendar.google.com")


def private(google, event_id="meet"):
    return google.events[event_id].get("extendedProperties", {}).get("private", {})


def shown(google):
    event = google.events["meet"]
    return (event["summary"], event["start"]["dateTime"], event["end"]["dateTime"])


BEFORE = ("모임", "2026-12-26T11:00:00+09:00", "2026-12-26T12:00:00+09:00")
AFTER = (CHANGE["title"], CHANGE["start"], CHANGE["end"])


def test_lists_timed_all_day_and_untitled(google, calendar):
    google.add(
        {
            "id": "holiday",
            "status": "confirmed",
            "start": {"date": "2026-12-26"},
            "end": {"date": "2026-12-27"},
        }
    )
    google.add(timed("gone", "취소", "13:00", "14:00") | {"status": "cancelled"})
    google.add(timed("weekly_20261226", "반복 하나", "16:00", "17:00"))

    meet, holiday, weekly = calendar.events(SEOUL_9, SEOUL_18)
    assert (meet.id, meet.title, meet.all_day) == ("meet", "모임", False)
    assert meet.start == datetime.fromisoformat(BEFORE[1])
    assert (holiday.title, holiday.all_day) == ("", True)
    assert holiday.end == datetime.fromisoformat("2026-12-27T00:00:00+09:00")
    assert weekly.id == "weekly_20261226"
    assert google.listed[0]["singleEvents"] == "true"


def test_reads_every_page(google, calendar):
    google.page_size = 1
    google.add(timed("b", "둘", "13:00", "14:00"))
    google.add(timed("c", "셋", "15:00", "16:00"))

    assert [e.id for e in calendar.events(SEOUL_9, SEOUL_18)] == ["meet", "b", "c"]


def test_too_many_pages_is_not_a_short_list(google, calendar):
    google.page_size = 1
    for number in range(10):
        google.add(timed(f"e{number}", "일정", "13:00", "14:00"))

    with pytest.raises(LookupUnavailable):
        calendar.events(SEOUL_9, SEOUL_18)
    assert len(google.sent) == 10


@pytest.mark.parametrize(
    "faults", [[403], [ReadTimeout, 500, 429], [answer(200)], [None, 500, 500, 500]]
)
def test_failed_list_is_not_empty(google, calendar, faults):
    google.page_size = 1
    google.add(timed("b", "둘", "13:00", "14:00"))
    if isinstance(faults[0], Response):
        broken = faults[0]
        google.handle = lambda *args: broken
        faults = []
    google.faults = faults

    with pytest.raises(LookupUnavailable):
        calendar.events(SEOUL_9, SEOUL_18)


def test_update_find_verify_and_restore(google, calendar):
    action = calendar.update_event_action()
    assert action.name == "calendar.update_event"
    assert action.find_existing(RUN) is None

    external_id = action.do(CHANGE, RUN)
    assert shown(google) == AFTER
    assert google.events["meet"]["description"] == "메모"  # 다른 값은 그대로다
    assert private(google)["globee_old_title"] == "모임"
    assert action.find_existing(RUN) == external_id
    assert action.verify(external_id)

    action.undo(external_id)
    assert shown(google) == BEFORE
    assert private(google) == {}
    assert not action.verify(external_id)
    assert action.find_existing(RUN) is None
    action.undo(external_id)  # 이미 되돌렸어도 성공이다


def test_everything_else_survives(google, calendar):
    """반복 일정 중 하루. 고칠 때도 되돌릴 때도 제목과 시각 말고는 그대로다."""
    google.edit(
        "meet",
        recurringEventId="weekly",
        attendees=[{"email": "a@example.com"}],
        reminders={"useDefault": False},
        attachments=[{"fileUrl": "https://example.com/file"}],
        conferenceData={"conferenceId": "abc"},
        extendedProperties={"private": {"mine": "1"}, "shared": {"theirs": "2"}},
        start={"dateTime": "2026-12-26T02:00:00Z", "timeZone": "America/New_York"},
        end={"dateTime": "2026-12-26T03:00:00Z", "timeZone": "America/New_York"},
    )
    before = google.events["meet"]
    ours = ("summary", "start", "end", "extendedProperties", "etag")

    external_id = calendar.update(CHANGE, RUN)
    after = google.events["meet"]
    for key in before.keys() - set(ours):
        assert after[key] == before[key]
    assert after["extendedProperties"]["shared"] == {"theirs": "2"}
    assert private(google)["mine"] == "1"

    calendar.restore(external_id)
    assert {**google.events["meet"], "etag": ""} == {**before, "etag": ""}


def test_rename_keeps_time_zone(google, calendar):
    start = {"dateTime": "2026-12-26T02:00:00Z", "timeZone": "America/New_York"}
    google.edit("meet", start=start)
    same = {"start": "2026-12-26T11:00:00", "end": "2026-12-26T12:00:00"}

    calendar.update({**CHANGE, **same}, RUN)
    assert google.events["meet"]["start"] == start


def test_event_id_is_encoded(google, calendar):
    google.add(timed("a#b", "모임", "11:00", "12:00"))

    calendar.restore(calendar.update({**CHANGE, "event_id": "a#b"}, RUN))
    assert google.events["a#b"]["summary"] == "모임"


@pytest.mark.parametrize("content", [b"<html>", b"[]", b'{"id": "meet"}'])
def test_broken_event_is_refused_before_sending(google, calendar, content):
    broken = answer(200)
    broken._content = content
    google.handle = lambda *args: broken

    with pytest.raises(RejectedError):
        calendar.update(CHANGE, RUN)
    assert "PUT" not in google.sent


@pytest.mark.parametrize(
    ("faults", "puts"),
    [
        ([None, ReadTimeout], 1),  # 고쳐졌는데 답이 끊겼다
        ([None, ConnectTimeout], 2),  # 닿지 못했다
        ([None, 503], 2),
    ],
)
def test_lost_answer(google, calendar, faults, puts):
    google.faults = faults
    change = {**CHANGE, "allow_overlap": True}

    assert calendar.update(change, RUN) == f"meet|{RUN}"
    assert shown(google) == AFTER
    assert google.sent.count("PUT") == puts
    assert private(google)["globee_old_title"] == "모임"


@pytest.mark.parametrize(
    "faults",
    [
        [None, 503, None, 503],  # 끝내 모른다
        [None, ConnectTimeout, None, 403],  # 처음 것이 늦게 반영될 수 있다
    ],
)
def test_unknown_update(google, calendar, faults):
    google.faults = faults

    with pytest.raises(ResultUnknownError):
        calendar.update({**CHANGE, "allow_overlap": True}, RUN)


def test_cannot_look_up_after_lost_answer(google, calendar):
    google.faults = [None, ReadTimeout, 500, 500, 500]

    with pytest.raises(LookupUnavailable):
        calendar.update({**CHANGE, "allow_overlap": True}, RUN)
    assert google.sent.count("PUT") == 1


@pytest.mark.parametrize(
    ("lost", "error"),
    [
        ([], RejectedError),
        # 처음 것이 반영된 뒤 덮였는지, 처음부터 못 닿았는지 구별할 수 없다
        ([ConnectTimeout], ResultUnknownError),
    ],
)
def test_person_changed_while_updating(google, calendar, lost, error):
    google.before_put = lambda: google.edit("meet", summary="사람이 바꿈")
    google.faults = [None, *lost]

    with pytest.raises(error):
        calendar.update({**CHANGE, "allow_overlap": True}, RUN)
    assert google.events["meet"]["summary"] == "사람이 바꿈"
    assert private(google) == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"summary": "사람이 바꿈"},
        {"start": {"dateTime": "2026-12-26T13:00:00+09:00"}},
        {"end": {"dateTime": "2026-12-26T16:00:00+09:00"}},
        {"start": {"date": "2026-12-26"}, "end": {"date": "2026-12-27"}},
    ],
)
def test_restore_keeps_what_a_person_changed(google, calendar, changes):
    external_id = calendar.update(CHANGE, RUN)
    google.edit("meet", **changes)
    kept = google.events["meet"]

    with pytest.raises(RejectedError):
        calendar.restore(external_id)
    assert google.events["meet"] == kept
    assert calendar.is_updated(external_id)  # Runner가 되돌렸다고 보면 안 된다


def test_person_changed_while_restoring(google, calendar):
    external_id = calendar.update(CHANGE, RUN)
    google.before_put = lambda: google.edit("meet", summary="사람이 바꿈")

    with pytest.raises(RejectedError):
        calendar.restore(external_id)
    assert google.events["meet"]["summary"] == "사람이 바꿈"
    assert calendar.is_updated(external_id)


def test_same_instant_in_another_zone_is_not_a_change(google, calendar):
    external_id = calendar.update(CHANGE, RUN)
    google.edit("meet", start={"dateTime": "2026-12-26T05:00:00+00:00"})

    calendar.restore(external_id)
    assert shown(google) == BEFORE


@pytest.mark.parametrize(
    ("faults", "puts"), [([None, ReadTimeout], 1), ([None, ConnectTimeout], 2)]
)
def test_lost_answer_while_restoring(google, calendar, faults, puts):
    external_id = calendar.update(CHANGE, RUN)
    google.sent.clear()
    google.faults = faults

    calendar.restore(external_id)
    assert shown(google) == BEFORE
    assert google.sent.count("PUT") == puts


def test_restore_does_not_undo_a_later_run(google, calendar):
    first = calendar.update(CHANGE, "run-1")
    calendar.update({**CHANGE, "title": "두 번째 실행"}, "run-2")

    with pytest.raises(RejectedError):
        calendar.restore(first)
    assert google.events["meet"]["summary"] == "두 번째 실행"
    assert calendar.is_updated(first)


def test_overwritten_after_lost_answer_is_unknown(google, calendar):
    """첫 요청이 반영됐는데 답이 끊기고, 확인하기 전에 다른 실행이 덮었다."""
    change = {**CHANGE, "allow_overlap": True}
    real, done = google.request, []

    def request(method, url, **more):
        response = real(method, url, **more)
        if method == "PUT" and not done:
            done.append(1)
            calendar.update({**change, "title": "두 번째 실행"}, "run-2")
            raise ReadTimeout
        return response

    google.request = request
    with pytest.raises(ResultUnknownError):
        calendar.update(change, "run-1")
    assert google.events["meet"]["summary"] == "두 번째 실행"


def test_earlier_runs_stay_updated_after_a_later_undo(google, calendar):
    """뒤 실행을 되돌리면 앞 실행이 고친 값이 남는다. 되돌렸다고 보면 안 된다."""
    first = calendar.update(CHANGE, "run-1")
    second = calendar.update({**CHANGE, "title": "둘"}, "run-2")
    third = calendar.update({**CHANGE, "title": "셋"}, "run-3")

    calendar.restore(third)
    calendar.restore(third)  # 이미 되돌렸어도 성공이다
    assert not calendar.is_updated(third)
    assert google.events["meet"]["summary"] == "둘"
    for earlier in (first, second):
        with pytest.raises(RejectedError):
            calendar.restore(earlier)
        assert calendar.is_updated(earlier)

    fourth = calendar.update({**CHANGE, "title": "넷"}, "run-4")  # 또 고칠 수 있다
    calendar.restore(fourth)
    assert not calendar.is_updated(fourth)
    assert google.events["meet"]["summary"] == "둘"


def test_midnight_event_made_all_day_is_a_change(google, calendar):
    midnight = {"start": "2026-12-26T00:00:00", "end": "2026-12-27T00:00:00"}
    external_id = calendar.update({**CHANGE, **midnight}, RUN)
    google.edit("meet", start={"date": "2026-12-26"}, end={"date": "2026-12-27"})

    with pytest.raises(RejectedError):
        calendar.restore(external_id)
    assert calendar.is_updated(external_id)


def test_one_run_updates_an_event_once(google, calendar):
    calendar.update(CHANGE, "run-1:a")

    with pytest.raises(RejectedError):
        calendar.update({**CHANGE, "title": "또"}, "run-1:b")
    assert private(google)["globee_old_title"] == "모임"


def test_same_marker_is_not_sent_again(google, calendar):
    calendar.update(CHANGE, RUN)
    calendar.update(CHANGE, RUN)

    assert google.sent.count("PUT") == 1


def test_own_time_is_not_an_overlap(google, calendar):
    half_later = {
        **CHANGE,
        "start": "2026-12-26T11:30:00",
        "end": "2026-12-26T12:30:00",
    }

    calendar.update(half_later, RUN)
    assert shown(google)[1] == "2026-12-26T11:30:00+09:00"


def test_other_event_is_an_overlap(google, calendar):
    google.add(timed("other", "다른 일정", "14:30", "16:00"))

    with pytest.raises(EventOverlap):
        calendar.update(CHANGE, RUN)
    assert shown(google) == BEFORE
    calendar.update({**CHANGE, "allow_overlap": True}, RUN)


def test_free_event_and_rename_are_not_overlaps(google, calendar):
    google.add(timed("free", "표시만", "14:00", "15:00", transparency="transparent"))
    declined = [{"self": True, "responseStatus": "declined"}]
    google.add(timed("no", "거절함", "14:00", "15:00", attendees=declined))
    calendar.update(CHANGE, "run-1")

    google.add(timed("other", "같은 시간", "14:00", "15:00"))
    calendar.update({**CHANGE, "title": "이름만"}, "run-2")
    assert google.events["meet"]["summary"] == "이름만"


@pytest.mark.parametrize(
    "faults", [[403], [ReadTimeout, 500, 429], [None, 500, 500, 500]]
)
def test_nothing_is_sent_when_reading_fails(google, calendar, faults):
    google.faults = faults

    with pytest.raises(RejectedError):
        calendar.update(CHANGE, RUN)
    assert "PUT" not in google.sent


@pytest.mark.parametrize(
    ("change", "setup"),
    [
        ({"title": "가" * 1025}, {}),
        ({}, {"summary": "가" * 1025}),
        ({"end": CHANGE["start"]}, {}),
        ({"start": "내일 오후"}, {}),
        ({"end": None}, {}),
        ({"event_id": ""}, {}),
        ({"event_id": "me|et"}, {}),
        ({"event_id": 1}, {}),
        ({"title": None}, {}),
        ({"event_id": "nothing"}, {}),
        # 종일 일정은 시간을 바꿀 수 없다. 제목만 바꾸는 것은 아래에서 확인한다
        ({}, {"start": {"date": "2026-12-26"}, "end": {"date": "2026-12-27"}}),
        ({}, {"recurrence": ["RRULE:FREQ=WEEKLY"]}),
    ],
)
def test_refused_before_sending(google, calendar, change, setup):
    google.edit("meet", **setup)

    with pytest.raises(RejectedError):
        calendar.update({**CHANGE, **change}, RUN)
    assert "PUT" not in google.sent


def test_long_marker_is_refused_and_limit_is_allowed(google, calendar):
    with pytest.raises(RejectedError):
        calendar.update(CHANGE, "r" * 1025)
    assert calendar.update({**CHANGE, "title": "가" * 1024}, RUN)


def test_deleted_event(google, calendar):
    external_id = calendar.update(CHANGE, RUN)
    google.edit("meet", status="cancelled")

    calendar.restore(external_id)
    assert not calendar.is_updated(external_id)


def test_errors_do_not_contain_titles_or_ids(google, calendar):
    external_id = calendar.update({**CHANGE, "title": "비밀 제목"}, RUN)
    google.edit("meet", summary="비밀 제목 2")

    with pytest.raises(RejectedError) as caught:
        calendar.restore(external_id)
    assert "비밀" not in str(caught.value) and "meet" not in str(caught.value)


ALL_DAY = {"start": {"date": "2026-12-26"}, "end": {"date": "2026-12-27"}}
SAME_DAY = {
    "event_id": "meet",
    "title": "생일 (선물 준비 완료)",
    "start": "2026-12-26T00:00:00+09:00",
    "end": "2026-12-27T00:00:00+09:00",
}


def test_all_day_title_is_changed_and_restored(google, calendar):
    google.edit("meet", summary="생일", **ALL_DAY)
    external_id = calendar.update(SAME_DAY, RUN)
    assert google.events["meet"]["summary"] == "생일 (선물 준비 완료)"
    assert google.events["meet"]["start"] == ALL_DAY["start"]
    assert calendar.is_updated(external_id)

    calendar.restore(external_id)
    event = google.events["meet"]
    assert (event["summary"], event["start"], event["end"]) == (
        "생일",
        ALL_DAY["start"],
        ALL_DAY["end"],
    )
    assert not calendar.is_updated(external_id)


def test_all_day_moved_by_a_person_is_not_restored(google, calendar):
    google.edit("meet", **ALL_DAY)
    external_id = calendar.update(SAME_DAY, RUN)
    google.edit("meet", start={"date": "2026-12-25"})
    with pytest.raises(RejectedError):
        calendar.restore(external_id)


def test_free_events_are_listed_but_not_busy(google, calendar):
    google.add(timed("free", "표시만", "14:00", "15:00", transparency="transparent"))
    start = datetime.fromisoformat("2026-12-26T00:00:00+09:00")

    found = calendar.events(start, start + timedelta(days=1))

    assert {e.id: e.busy for e in found} == {"meet": True, "free": False}


@pytest.mark.parametrize(
    "times",
    [
        {"start": "2026-12-26", "end": "2026-12-27"},
        {"start": "2026-12-26"},
        {"end": "2026-12-27"},
    ],
)
def test_dates_are_not_turned_into_midnight(google, calendar, times):
    with pytest.raises(RejectedError):
        calendar.update({**CHANGE, **times}, RUN)
    assert google.sent == []
