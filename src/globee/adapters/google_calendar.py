"""Google Calendar 일정 만들기, 조회, 고치기, 삭제, 일정 목록과 바쁜 시간 읽기."""

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import cast
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException, Response, Session

from globee.core import connections
from globee.core.contract import Action
from globee.core.errors import (
    InvalidInput,
    LookupUnavailable,
    RejectedError,
    ResultUnknownError,
    RetryableError,
)
from globee.core.retry import retry_read
from globee.core.toolcalls import note_retry, tracked

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
]
API = "https://www.googleapis.com/calendar/v3"
READ_TIMEOUT = 10
WRITE_TIMEOUT = 15
SEOUL = ZoneInfo("Asia/Seoul")
PAGE_SIZE = 2500  # 문서의 최댓값
MAX_PAGES = 10
DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")  # 종일 일정의 값
# 일정 전체를 바꿀 때 첨부파일과 화상회의 링크도 함께 다룬다고 알린다
KEEP_ALL = {"supportsAttachments": "true", "conferenceDataVersion": 1}
MAX_VALUE = 1024  # extendedProperties 값. 더 길면 Google이 말없이 자른다

# 고친 일정의 extendedProperties.private에 남기는 것
MARKER = "globee_marker"
OLD = "globee_old_"
NEW = "globee_new_"
UNDONE = "globee_undone"  # 앞 실행의 표식을 돌려놓을 때, 되돌린 실행의 표식


class EventOverlap(RejectedError):
    """그 시간에 다른 일정이 있어 만들지 않았다."""


@dataclass
class Event:
    id: str
    title: str  # 제목이 없으면 빈 글자
    start: datetime
    end: datetime  # 종일 일정은 마지막 날의 다음 날 0시
    all_day: bool
    busy: bool = True  # "한가함"이거나 거절한 초대면 False


def event_id(marker: str) -> str:
    """표식이 같으면 일정 ID도 같다. 그래서 두 번 보내도 일정은 하나만 생긴다."""
    return hashlib.sha256(marker.encode()).hexdigest()


class GoogleCalendar:
    def __init__(self, session: Session, calendar_id: str) -> None:
        self.session = session
        self.calendar_id = calendar_id
        self.url = f"{API}/calendars/{quote(calendar_id, safe='')}/events"

    def get(self, external_id: str) -> dict | None:
        """일정을 읽는다. 없거나 지워졌으면 None. 화면에 띄울 주소는 htmlLink에 있다."""
        response = self._read("GET", f"{self.url}/{external_id}")
        if response.status_code in (404, 410):
            return None
        if not response.ok:
            raise LookupUnavailable(f"캘린더 조회 거절: {response.status_code}")
        try:
            event = response.json()
            return None if event["status"] == "cancelled" else event
        except (KeyError, TypeError, ValueError):
            raise LookupUnavailable("일정을 읽을 수 없습니다") from None

    @tracked("calendar.event")
    def event(self, external_id: str) -> Event | None:
        """일정 하나. 없거나 지워졌으면 None."""
        found = self._get_by_id(external_id)
        try:
            return None if found is None else _event(found)
        except (KeyError, TypeError, ValueError):
            raise LookupUnavailable("일정을 읽을 수 없습니다") from None

    @tracked("calendar.busy")
    def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        """바쁜 시간(시작, 끝)을 이른 순서로 돌려준다.

        일정 제목은 읽지 않는다. start와 end에는 시간대가 있어야 한다.
        """
        response = self._read(
            "POST",
            f"{API}/freeBusy",
            json={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "timeZone": "Asia/Seoul",
                "items": [{"id": self.calendar_id}],
            },
        )
        if not response.ok:
            raise LookupUnavailable(f"바쁜 시간 조회 거절: {response.status_code}")
        found = response.json()["calendars"][self.calendar_id]
        # 캘린더를 못 찾아도 200으로 답한다. 비어 있는 것이 아니다
        if found.get("errors"):
            raise LookupUnavailable("캘린더의 바쁜 시간을 볼 수 없습니다")
        return sorted(
            (datetime.fromisoformat(slot["start"]), datetime.fromisoformat(slot["end"]))
            for slot in found["busy"]
        )

    @tracked("calendar.events")
    def events(self, start: datetime, end: datetime) -> list[Event]:
        """기간에 걸친 일정을 이른 순서로 돌려준다. 반복 일정은 하나씩 펼친다.

        start와 end에는 시간대가 있어야 한다.
        """
        try:
            return [_event(item) for item in self._between(start, end)]
        except (KeyError, TypeError, ValueError):
            raise LookupUnavailable("일정 목록을 읽을 수 없습니다") from None

    def _between(self, start: datetime, end: datetime) -> list[dict]:
        return self._list(
            {
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "orderBy": "startTime",
                "timeZone": "Asia/Seoul",
            }
        )

    def _list(self, params: dict) -> list[dict]:
        params = {**params, "singleEvents": "true", "maxResults": PAGE_SIZE}
        found: list[dict] = []
        for _ in range(MAX_PAGES):
            response = self._read("GET", self.url, params=params)
            if not response.ok:
                raise LookupUnavailable(f"일정 목록 조회 거절: {response.status_code}")
            try:
                page = response.json()
                found += [e for e in page["items"] if e["status"] != "cancelled"]
                token = page.get("nextPageToken")  # 빈 쪽에도 있을 수 있다
            except (KeyError, TypeError, ValueError, AttributeError):
                raise LookupUnavailable("일정 목록을 읽을 수 없습니다") from None
            if not token:
                return found
            params = {**params, "pageToken": token}
        raise LookupUnavailable("일정이 너무 많아 끝까지 읽지 못했습니다")

    def create(self, data: dict, marker: str) -> str:
        """data: title, start, end(ISO 형식 글자), description, location, allow_overlap(선택)

        start와 end가 날짜만 있으면("2026-12-26") 종일 일정이다. end는 마지막 날의 다음 날이다.
        종일은 시간을 막지 않는다. "한가함"으로 만들고 겹침도 확인하지 않는다.

        시간 있는 일정은 그 시간에 다른 일정이 있으면 만들지 않는다. 사람이 겹치는 것을 보고도
        승인했을 때만 allow_overlap을 True로 준다.
        """
        external_id = event_id(marker)
        all_day = _is_all_day(data)
        if not all_day and not data.get("allow_overlap") and self._overlaps(data):
            raise EventOverlap("그 시간에 이미 다른 일정이 있습니다")
        body = {
            "id": external_id,
            "summary": data["title"],
            "description": data.get("description", ""),
            "location": data.get("location", ""),
        }
        for key in ("start", "end"):
            body[key] = (
                {"date": data[key]}
                if all_day
                else {"dateTime": data[key], "timeZone": "Asia/Seoul"}
            )
        if all_day:
            body["transparency"] = "transparent"  # 구글의 기본값은 "바쁨"이다
        # 결과를 모르면 조회해 보고, 없을 때만 한 번 더 보낸다
        for resent in (False, True):
            if resent:
                note_retry()
            response = self._send("POST", self.url, WRITE_TIMEOUT, json=body)
            if response is not None and response.ok:
                return external_id
            if response is not None and response.status_code != 409:
                if resent:  # 처음 보낸 것이 뒤늦게 반영될 수 있다
                    break
                raise RejectedError(f"일정 만들기 거절: {response.status_code}")
            if self.get(external_id):
                return external_id
            if response is not None:
                raise RejectedError("같은 표식의 일정이 이미 지워졌습니다")
        raise ResultUnknownError("일정이 만들어졌는지 알 수 없습니다")

    def _overlaps(self, data: dict) -> bool:
        # shortcut: 확인과 만들기 사이의 짧은 틈에 생긴 일정은 못 막는다. 문제가 되면 잠금을 쓴다
        start, end = (datetime.fromisoformat(data[key]) for key in ("start", "end"))
        try:
            return bool(
                self.busy(
                    start if start.tzinfo else start.replace(tzinfo=SEOUL),
                    end if end.tzinfo else end.replace(tzinfo=SEOUL),
                )
            )
        except LookupUnavailable:
            # 아직 아무것도 보내지 않았으니 결과를 모르는 것이 아니다
            raise RejectedError("겹치는지 확인할 수 없어 만들지 않았습니다") from None

    def delete(self, external_id: str) -> None:
        response = self._send("DELETE", f"{self.url}/{external_id}", WRITE_TIMEOUT)
        if response is None:
            raise ResultUnknownError("일정이 지워졌는지 알 수 없습니다")
        if not response.ok and response.status_code not in (404, 410):
            raise RejectedError(f"일정 삭제 거절: {response.status_code}")

    def find(self, marker: str) -> str | None:
        external_id = event_id(marker)
        return external_id if self.get(external_id) else None

    def update(self, data: dict, marker: str) -> str:
        """data: event_id, title, start, end(ISO 형식 글자), allow_overlap(선택)

        옛 값을 일정에 함께 적어 두고 고친다. "일정 ID|표식"을 돌려준다.
        """
        try:
            target, title = data["event_id"], data["title"]
            if any(_is_date(data[key]) for key in ("start", "end")):
                raise ValueError  # 0시로 바꿔 고치지 않는다
            start, end = (_aware(data[key]) for key in ("start", "end"))
        except (KeyError, TypeError, ValueError):  # 아직 아무것도 보내지 않았다
            raise RejectedError("고칠 내용의 형식이 올바르지 않습니다") from None
        if not isinstance(target, str) or not isinstance(title, str):
            raise RejectedError("고칠 내용의 형식이 올바르지 않습니다")
        if not target or "|" in target or end <= start:
            raise RejectedError("고칠 일정이나 시각이 올바르지 않습니다")
        if max(len(title), len(marker)) > MAX_VALUE:
            raise RejectedError("제목이나 표식이 너무 깁니다")
        external_id = f"{target}|{marker}"

        try:
            event = self._get_by_id(target)
        except LookupUnavailable:  # 아직 아무것도 보내지 않았다
            raise RejectedError("고칠 일정을 읽을 수 없습니다") from None
        if event is None:
            raise RejectedError("고칠 일정이 없습니다")
        before = _private(event)
        if before.get(MARKER) == marker:
            return external_id
        # 한 실행이 같은 일정을 두 번 고치면 처음 옛 값을 잃는다
        if before.get(MARKER, "").split(":")[0] == marker.split(":")[0]:
            raise RejectedError("한 실행에서 같은 일정은 한 번만 고칩니다")
        if "recurrence" in event:
            raise RejectedError("반복 일정 전체는 고치지 않습니다")
        old_title = event.get("summary", "")
        if len(old_title) > MAX_VALUE:
            raise RejectedError("옛 제목이 너무 길어 보관할 수 없습니다")

        moved = (start, end) != (_time(event["start"]), _time(event["end"]))
        if moved and "dateTime" not in event["start"]:
            raise RejectedError("종일 일정은 제목만 고칩니다")
        if moved and not data.get("allow_overlap"):
            self._refuse_overlap(start, end, target)

        saved = {MARKER: marker, f"{OLD}title": old_title, f"{NEW}title": title}
        if MARKER in before:  # 되돌릴 때 앞 실행의 표식도 돌려놓는다
            saved[f"{OLD}marker"] = before[MARKER]
        for key, moment in (("start", start), ("end", end)):
            # 종일 일정은 날짜만 있다. 되돌릴 때 글자 모양으로 구분한다
            saved[f"{OLD}{key}"] = event[key].get("dateTime") or event[key]["date"]
            saved[f"{OLD}{key}_zone"] = event[key].get("timeZone", "")
            saved[f"{NEW}{key}"] = moment.isoformat()
        body = {**event, "summary": title}
        if moved:  # 제목만 고칠 때는 일정의 시간대를 그대로 둔다
            for key, moment in (("start", start), ("end", end)):
                body[key] = {"dateTime": moment.isoformat(), "timeZone": "Asia/Seoul"}
        others = event.get("extendedProperties", {})
        body["extendedProperties"] = {**others, "private": {**before, **saved}}

        self._replace(target, body, lambda now: _private(now).get(MARKER) == marker)
        return external_id

    def _refuse_overlap(self, start: datetime, end: datetime, own_id: str) -> None:
        """freeBusy는 어느 일정인지 알려주지 않아서, 자기를 빼려면 목록으로 본다."""
        try:
            others = self._between(start, end)
        except LookupUnavailable:
            raise RejectedError("겹치는지 확인할 수 없어 고치지 않았습니다") from None
        if any(other["id"] != own_id and _is_busy(other) for other in others):
            raise EventOverlap("그 시간에 이미 다른 일정이 있습니다")

    def restore(self, external_id: str) -> None:
        """고치기 전 값과 표식으로 되돌린다. 그 뒤에 바뀌었으면 덮어쓰지 않는다."""
        target, marker = external_id.split("|", 1)
        event = self._get_by_id(target)
        if event is None or not _is_applied(event, marker):
            return  # 지워졌거나 이미 되돌렸다
        private = dict(_private(event))
        if private[MARKER] != marker:
            raise RejectedError("다른 실행이 고친 일정이라 덮어쓰지 않습니다")
        try:
            all_day = "T" not in private[f"{OLD}start"]
            kind = "date" if all_day else "dateTime"
            changed = event.get("summary", "") != private.get(f"{NEW}title", "") or any(
                kind not in event[key]
                or _time(event[key]) != datetime.fromisoformat(private[f"{NEW}{key}"])
                for key in ("start", "end")
            )
            body = {**event, "summary": private.get(f"{OLD}title", "")}
            for key in ("start", "end"):
                body[key] = {kind: private[f"{OLD}{key}"]}
                if zone := private.get(f"{OLD}{key}_zone"):
                    body[key]["timeZone"] = zone
        except (KeyError, ValueError):  # 종일 일정으로 바꿨거나 보관한 값이 없다
            changed = True
        if changed:
            raise RejectedError("그 뒤에 바뀐 일정이라 덮어쓰지 않습니다")

        kept = {
            key: value
            for key, value in private.items()
            if key not in (MARKER, UNDONE) and not key.startswith((OLD, NEW))
        }
        if earlier := private.get(f"{OLD}marker"):
            # 앞 실행의 옛 값은 남아 있지 않다. 표식이 있어야 되돌렸다고 잘못 보지 않는다
            kept |= {MARKER: earlier, UNDONE: marker}
        body["extendedProperties"] = {**event["extendedProperties"], "private": kept}
        self._replace(target, body, lambda now: not _is_applied(now, marker))

    def is_updated(self, external_id: str) -> bool:
        """아직 되돌리지 않았는지. 값이 그 뒤에 바뀌었어도 True다."""
        target, marker = external_id.split("|", 1)
        event = self._get_by_id(target)
        return event is not None and _is_applied(event, marker)

    def find_updated(self, marker: str) -> str | None:
        found = self._list({"privateExtendedProperty": f"{MARKER}={marker}"})
        return f"{found[0]['id']}|{marker}" if found else None

    def _get_by_id(self, target: str) -> dict | None:
        return self.get(quote(target, safe=""))

    def _replace(self, target: str, body: dict, done: Callable[[dict], bool]) -> None:
        """읽은 뒤 바뀌지 않았을 때만 일정 전체를 바꾼다. done은 반영됐는지 본다."""
        url = f"{self.url}/{quote(target, safe='')}"
        headers = {"If-Match": body["etag"]}
        for resent in (False, True):
            if resent:
                note_retry()
            response = self._send(
                "PUT", url, WRITE_TIMEOUT, params=KEEP_ALL, json=body, headers=headers
            )
            if response is not None and response.ok:
                return
            if response is not None and response.status_code != 412:
                if resent:  # 처음 보낸 것이 뒤늦게 반영될 수 있다
                    break
                raise RejectedError(f"일정 고치기 거절: {response.status_code}")
            now = self._get_by_id(target)
            if now is not None and done(now):
                return
            if response is not None:
                if resent:  # 처음 보낸 것이 반영된 뒤에 다른 실행이 덮었을 수 있다
                    break
                raise RejectedError("그 사이 일정이 바뀌어 덮어쓰지 않았습니다")
        raise ResultUnknownError("일정이 고쳐졌는지 알 수 없습니다")

    def update_event_action(self) -> Action:
        return Action(
            name="calendar.update_event",
            do=self.update,
            undo=self.restore,
            verify=self.is_updated,
            find_existing=self.find_updated,
        )

    def create_event_action(self) -> Action:
        return Action(
            name="calendar.create_event",
            do=self.create,
            undo=self.delete,
            verify=lambda external_id: self.get(external_id) is not None,
            find_existing=self.find,
        )

    def _read(self, method: str, url: str, **body) -> Response:
        def once() -> Response:
            response = self._send(method, url, READ_TIMEOUT, **body)
            if response is None:
                raise RetryableError("캘린더를 조회할 수 없습니다")
            return response

        try:
            return retry_read(once)
        except RetryableError:
            raise LookupUnavailable("캘린더를 조회할 수 없습니다") from None

    def _send(self, method: str, url: str, timeout: int, **body) -> Response | None:
        """결과를 알 수 없으면(응답 없음, 구글 쪽 오류, 요청 과다) None."""
        try:
            response = self.session.request(method, url, timeout=timeout, **body)
        except (RequestException, GoogleAuthError):
            return None
        if response.status_code == 429 or response.status_code >= 500:
            return None
        return response


def _private(event: dict) -> dict:
    return event.get("extendedProperties", {}).get("private", {})


def _is_applied(event: dict, marker: str) -> bool:
    private = _private(event)
    return MARKER in private and private.get(UNDONE) != marker


def _is_busy(event: dict) -> bool:
    """freeBusy처럼 "한가함" 일정과 거절한 초대는 겹침이 아니다."""
    declined = any(
        guest.get("self") and guest.get("responseStatus") == "declined"
        for guest in event.get("attendees", [])
    )
    return event.get("transparency") != "transparent" and not declined


def _is_date(value: object) -> bool:
    return isinstance(value, str) and DATE_ONLY.fullmatch(value) is not None


def _is_all_day(data: dict) -> bool:
    """start와 end가 모두 날짜만이면 True. 섞였거나 틀린 날짜면 보내기 전에 거절한다."""
    dates = [_is_date(data[key]) for key in ("start", "end")]
    if not any(dates):
        return False
    if not all(dates):
        raise RejectedError("시각이 있는 값과 날짜만 있는 값은 섞을 수 없습니다")
    try:
        start, end = (date.fromisoformat(data[key]) for key in ("start", "end"))
    except ValueError:
        raise RejectedError("없는 날짜입니다") from None
    if end <= start:
        raise RejectedError("종일 일정의 end는 마지막 날의 다음 날이어야 합니다")
    return True


def _aware(value: str) -> datetime:
    """시간대가 없으면 서울 시각이다."""
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=SEOUL)


def _time(value: dict) -> datetime:
    """일정의 start나 end. 종일 일정은 날짜만 있다."""
    return _aware(value["dateTime"] if "dateTime" in value else value["date"])


def _event(item: dict) -> Event:
    return Event(
        id=item["id"],
        title=item.get("summary", ""),
        start=_time(item["start"]),
        end=_time(item["end"]),
        all_day="date" in item["start"],
        busy=_is_busy(item),
    )


def open_calendar() -> GoogleCalendar:
    """연결하지 않은 남의 글로브는 우리 DB에 적는 캘린더를 연다(LocalCalendar)."""
    # shortcut: 캘린더가 하나다. 글로브를 하나 더 만들 때 설치마다 정해진 캘린더를 고르게 한다
    try:
        calendar_id = connections.lookup("google_calendar")
    except connections.NotLinked:
        from globee.adapters.local_calendar import LocalCalendar  # 서로 가져다 쓴다

        db, workspace_id = cast(tuple, connections.current())  # 글로브 안에서만 난다
        return cast(GoogleCalendar, LocalCalendar(db, workspace_id))
    credentials = Credentials.from_service_account_file(
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=SCOPES
    )
    return GoogleCalendar(
        AuthorizedSession(credentials), calendar_id or os.environ["GOOGLE_CALENDAR_ID"]
    )


def service_email() -> str:
    """사용자가 자기 캘린더를 공유해 줄 로봇 계정."""
    return Credentials.from_service_account_file(
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=SCOPES
    ).service_account_email


def check_owner(calendar_id: str, code: str) -> None:
    """code를 제목에 적은 일정이 그 캘린더에 있어야 한다. 남의 ID만 알아서는 못 붙인다.

    남의 캘린더에 초대를 보내 일정을 띄울 수 있어서, 그 캘린더가 주최한 일정만 인정한다.
    """
    credentials = Credentials.from_service_account_file(
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=SCOPES
    )
    calendar = GoogleCalendar(AuthorizedSession(credentials), calendar_id)
    # q로 코드가 든 일정만 받고, 한 쪽에 최대한 담아 뒤로 밀리지 않게 한다
    params = {"q": code, "singleEvents": "true", "maxResults": PAGE_SIZE}
    response = calendar._read("GET", calendar.url, params=params)
    if response.status_code in (403, 404):
        raise InvalidInput(
            "캘린더를 볼 수 없어요. 로봇 계정에 공유했는지 확인해 주세요"
        )
    if not response.ok:
        raise LookupUnavailable(f"일정 목록 조회 거절: {response.status_code}")
    try:
        body = response.json()
        role = body["accessRole"]
        proven = any(
            event.get("summary", "").strip() == code
            and event.get("organizer", {}).get("email", "").lower()
            == calendar_id.lower()
            for event in body["items"]
            if event.get("status") != "cancelled"
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise LookupUnavailable("일정 목록을 읽을 수 없습니다") from None
    if role not in ("writer", "owner"):
        raise InvalidInput("공유 권한을 '일정 변경'으로 해 주세요")
    if not proven:
        raise InvalidInput("확인 코드를 제목으로 한 일정을 그 캘린더에 만들어 주세요")
