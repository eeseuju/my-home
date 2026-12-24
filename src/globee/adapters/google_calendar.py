"""Google Calendar 일정 만들기, 조회, 삭제, 바쁜 시간 읽기."""

import hashlib
import os
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException, Response, Session

from globee.core.contract import Action
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
]
API = "https://www.googleapis.com/calendar/v3"
READ_TIMEOUT = 10
WRITE_TIMEOUT = 15
SEOUL = ZoneInfo("Asia/Seoul")


class EventOverlap(RejectedError):
    """그 시간에 다른 일정이 있어 만들지 않았다."""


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
        event = response.json()
        return None if event["status"] == "cancelled" else event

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

    def create(self, data: dict, marker: str) -> str:
        """data: title, start, end(ISO 형식 글자), description(선택), allow_overlap(선택)

        그 시간에 다른 일정이 있으면 만들지 않는다. 사람이 겹치는 것을 보고도
        승인했을 때만 allow_overlap을 True로 준다.
        """
        external_id = event_id(marker)
        if not data.get("allow_overlap") and self._overlaps(data):
            raise EventOverlap("그 시간에 이미 다른 일정이 있습니다")
        body = {
            "id": external_id,
            "summary": data["title"],
            "description": data.get("description", ""),
            "start": {"dateTime": data["start"], "timeZone": "Asia/Seoul"},
            "end": {"dateTime": data["end"], "timeZone": "Asia/Seoul"},
        }
        # 결과를 모르면 조회해 보고, 없을 때만 한 번 더 보낸다
        for resent in (False, True):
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

    def create_event_action(self) -> Action:
        return Action(
            name="calendar.create_event",
            do=self.create,
            undo=self.delete,
            verify=lambda external_id: self.get(external_id) is not None,
            find_existing=self.find,
        )

    def _read(self, method: str, url: str, **body) -> Response:
        for _ in range(3):  # 처음 1번 + 다시 2번
            response = self._send(method, url, READ_TIMEOUT, **body)
            if response is not None:
                return response
        raise LookupUnavailable("캘린더를 조회할 수 없습니다")

    def _send(self, method: str, url: str, timeout: int, **body) -> Response | None:
        """결과를 알 수 없으면(응답 없음, 구글 쪽 오류, 요청 과다) None."""
        try:
            response = self.session.request(method, url, timeout=timeout, **body)
        except (RequestException, GoogleAuthError):
            return None
        if response.status_code == 429 or response.status_code >= 500:
            return None
        return response


def open_calendar() -> GoogleCalendar:
    # shortcut: 캘린더가 하나다. 글로브를 하나 더 만들 때 설치마다 정해진 캘린더를 고르게 한다
    credentials = Credentials.from_service_account_file(
        os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=SCOPES
    )
    return GoogleCalendar(
        AuthorizedSession(credentials), os.environ["GOOGLE_CALENDAR_ID"]
    )
