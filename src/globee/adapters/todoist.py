"""Todoist 할 일 만들기, 찾기, 조회, 삭제. 문서: https://developer.todoist.com/api/v1/"""

import json
import os
from datetime import UTC, date, datetime
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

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
from globee.core.toolcalls import note_retry

API = "https://api.todoist.com/api/v1"
READ_TIMEOUT = 10
WRITE_TIMEOUT = 15
PAGE_SIZE = 200  # 문서의 최댓값
MAX_PAGES = 50  # 같은 cursor가 계속 와도 멈춘다. 할 일 10,000개까지 본다


class Todoist:
    def __init__(self, session: Session, project_id: str | None = None) -> None:
        self.session = session
        self.project_id = project_id  # 없으면 Todoist가 관리함(Inbox)에 넣는다

    def create(self, data: dict, marker: str) -> str:
        """data: title. 선택: description, due(ISO), priority, labels(이름 목록)"""
        if not data.get("title"):
            raise RejectedError("할 일 제목이 비어 있습니다")
        tag = f"run:{marker}"
        args = {
            "content": data["title"],
            "description": "\n".join(filter(None, [data.get("description"), tag])),
        }
        if data.get("due"):
            args["due"] = _due(data["due"])
        if data.get("priority"):
            args["priority"] = data["priority"]  # 화면의 p1(가장 급함)이 API의 4다
        if data.get("labels"):
            args["labels"] = data["labels"]
        if self.project_id:
            args["project_id"] = self.project_id
        # 표식이 같으면 ID도 같다. Todoist는 성공한 uuid를 다시 받으면 또 만들지 않는다
        command = {
            "type": "item_add",
            "uuid": str(uuid5(NAMESPACE_URL, f"globee:todoist:command:{marker}")),
            "temp_id": str(uuid5(NAMESPACE_URL, f"globee:todoist:task:{marker}")),
            "args": args,
        }

        for attempt in range(2):  # 결과를 모르면 조회해 보고, 없을 때만 한 번 더 보낸다
            if attempt:
                note_retry()
            response = self._send(
                "POST",
                f"{API}/sync",
                WRITE_TIMEOUT,
                data={"commands": json.dumps([command])},
            )
            if response is not None:
                try:
                    task_id = _created_id(response, command)
                except RejectedError:
                    if attempt:  # 첫 요청이 늦게 반영될 수 있어 거절이라고 못 한다
                        raise ResultUnknownError(
                            "할 일이 만들어졌는지 알 수 없습니다"
                        ) from None
                    raise
                if task_id:
                    return task_id
            if found := self.find(marker):
                return found
        raise ResultUnknownError("할 일이 만들어졌는지 알 수 없습니다")

    def find(self, marker: str) -> str | None:
        """열린 할 일에서 표식을 찾는다. 끝 쪽까지 읽지 못하면 "없음"이라 하지 않는다."""
        tag = f"run:{marker}"
        params: dict = {"limit": PAGE_SIZE}
        for _ in range(MAX_PAGES):
            response = self._read(f"{API}/tasks", params=params)
            try:
                if not response.ok:
                    raise LookupUnavailable(
                        f"할 일 목록 조회 거절: {response.status_code}"
                    )
                page = response.json()
                for task in page["results"]:
                    # 줄 전체가 같아야 한다. run:x:1과 run:x:10은 다르다
                    if tag in (task["description"] or "").splitlines():
                        return task["id"]
                cursor = page["next_cursor"]
            except (ValueError, KeyError, TypeError):
                raise LookupUnavailable("할 일 목록을 읽을 수 없습니다") from None
            if not cursor:
                return None
            params = {"limit": PAGE_SIZE, "cursor": cursor}
        raise LookupUnavailable("할 일이 너무 많아 끝까지 찾지 못했습니다")

    def exists(self, external_id: str) -> bool:
        """지금 있는지. 완료한 할 일은 안 나올 수 있어 만든 직후와 지운 직후에만 쓴다."""
        response = self._read(f"{API}/tasks/{external_id}")
        if response.status_code == 404:
            return False
        if not response.ok:
            raise LookupUnavailable(f"할 일 조회 거절: {response.status_code}")
        try:
            return not response.json()["is_deleted"]
        except (ValueError, KeyError, TypeError):
            raise LookupUnavailable("할 일을 읽을 수 없습니다") from None

    def delete(self, external_id: str) -> None:
        response = self._send("DELETE", f"{API}/tasks/{external_id}", WRITE_TIMEOUT)
        if response is None:
            raise ResultUnknownError("할 일이 지워졌는지 알 수 없습니다")
        if not response.ok and response.status_code != 404:
            raise RejectedError(f"할 일 삭제 거절: {response.status_code}")

    def create_task_action(self) -> Action:
        return Action(
            name="todo.create_task",
            do=self.create,
            undo=self.delete,
            verify=self.exists,
            find_existing=self.find,
        )

    def _read(self, url: str, **kwargs) -> Response:
        def once() -> Response:
            response = self._send("GET", url, READ_TIMEOUT, **kwargs)
            if response is None:
                raise RetryableError("Todoist를 조회할 수 없습니다")
            return response

        try:
            return retry_read(once)
        except RetryableError:
            raise LookupUnavailable("Todoist를 조회할 수 없습니다") from None

    def _send(self, method: str, url: str, timeout: int, **kwargs) -> Response | None:
        """결과를 알 수 없으면(응답 없음, Todoist 쪽 오류, 요청 과다) None."""
        try:
            response = self.session.request(method, url, timeout=timeout, **kwargs)
        except RequestException:
            return None
        if response.status_code == 429 or response.status_code >= 500:
            return None
        return response


def _created_id(response: Response, command: dict) -> str | None:
    """만든 할 일의 ID. 거절이면 RejectedError, 답을 읽을 수 없으면 None(결과 모름)."""
    if not response.ok:
        raise RejectedError(f"할 일 만들기 거절: {response.status_code}")
    try:
        body = response.json()
        # HTTP 200이어도 명령은 실패할 수 있다. 오류 내용에는 할 일 글이 섞일 수 있어 버린다
        if body["sync_status"][command["uuid"]] != "ok":
            raise RejectedError("할 일 만들기 거절")
        return body["temp_id_mapping"][command["temp_id"]]
    except (ValueError, KeyError, TypeError):
        return None


def _due(value: str) -> dict:
    """ "2026-12-26"은 종일. 시각이 있으면 서울 시간으로 고정한다(시간대가 없어도 서울)."""
    try:
        if len(value) == 10:
            return {"date": date.fromisoformat(value).isoformat()}
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):  # 원래 예외에는 넣은 값이 들어 있다
        raise RejectedError("할 일 날짜 형식이 올바르지 않습니다") from None
    seoul = ZoneInfo("Asia/Seoul")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=seoul)
    utc = moment.astimezone(UTC)
    return {"date": f"{utc:%Y-%m-%dT%H:%M:%S}.000000Z", "timezone": str(seoul)}


def open_todoist() -> Todoist:
    """토큰이 없거나 빈 값이면 KeyError."""
    linked = connections.lookup("todoist")
    project: str | None
    if linked:  # "토큰" 또는 "토큰\n프로젝트 ID"
        token, _, project = linked.partition("\n")
    else:  # .env의 프로젝트 번호는 주인의 것이라 연결한 토큰에는 쓰지 않는다
        token = os.environ.get("TODOIST_TOKEN", "").strip()
        project = os.environ.get("TODOIST_PROJECT_ID")
    if not token:
        raise KeyError("TODOIST_TOKEN")
    session = Session()
    session.headers["Authorization"] = f"Bearer {token}"
    return Todoist(session, project or None)


def check_token(token: str, project_id: str | None) -> None:
    """저장하기 전에 한 번 읽어 본다. 프로젝트를 줬으면 그 토큰으로 보이는지도 본다."""
    path = f"/projects/{project_id}" if project_id else "/projects"
    try:
        with Session() as session:
            response = session.get(
                f"{API}{path}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=READ_TIMEOUT,
                allow_redirects=False,
            )
    except RequestException:
        raise LookupUnavailable("Todoist를 조회할 수 없습니다") from None
    if response.status_code == 200:
        return
    if response.status_code == 429 or response.status_code >= 500:
        raise LookupUnavailable("Todoist를 조회할 수 없습니다")
    raise InvalidInput("Todoist 토큰이나 프로젝트 ID가 맞지 않아요")
