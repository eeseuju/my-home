"""진짜 Todoist 대신 메모리에 할 일을 저장하는 가짜 Todoist로 시험한다."""

import json
from contextlib import nullcontext
from functools import partial
from uuid import uuid4

import pytest
from requests import ConnectTimeout, ReadTimeout, Response

from globee.adapters.todoist import Todoist, open_todoist
from globee.core import store
from globee.core.errors import LookupUnavailable, RejectedError, ResultUnknownError
from globee.core.runner import Runner

DATA = {"title": "등기부등본 확인"}


def answer(status, body=None):
    response = Response()
    response.status_code = status
    response._content = json.dumps(body or {}).encode()
    return response


class FakeTodoist:
    def __init__(self):
        self.tasks = {}
        self.done = {}  # 성공한 명령 uuid -> 할 일 ID
        self.page_size = 200
        self.reject = False  # 200으로 답하면서 명령은 거절한다
        self.sent = []  # 보낸 요청 종류
        self.commands = []  # 받은 item_add 명령
        self.faults = []  # 다음 요청부터 차례로 낼 문제. None이면 정상

    def request(self, method, url, timeout, data=None, params=None):
        self.sent.append(method)
        fault = self.faults.pop(0) if self.faults else None
        if isinstance(fault, int):
            return answer(fault)
        if fault is ConnectTimeout:  # Todoist에 닿지 못했다
            raise fault
        response = self.handle(method, url.rsplit("/", 1)[-1], data, params)
        if fault:  # Todoist는 처리했는데 응답이 끊겼다
            raise fault
        return response

    def handle(self, method, last, data, params):
        if last == "sync":
            [command] = json.loads(data["commands"])
            self.commands.append(command)
            uuid = command["uuid"]
            if self.reject:
                return answer(200, {"sync_status": {uuid: {"error_code": 20}}})
            if uuid not in self.done:
                task_id = f"task{len(self.done) + 1}"
                self.done[uuid] = task_id
                self.add(task_id, command["args"]["description"])
            mapping = {command["temp_id"]: self.done[uuid]}
            return answer(
                200, {"sync_status": {uuid: "ok"}, "temp_id_mapping": mapping}
            )
        if last == "tasks":
            start = int(params.get("cursor", 0))
            end = start + self.page_size
            found = list(self.tasks.values())
            cursor = str(end) if end < len(found) else None
            return answer(200, {"results": found[start:end], "next_cursor": cursor})
        if last not in self.tasks:
            return answer(404)
        if method == "DELETE":
            del self.tasks[last]
            return answer(204)
        return answer(200, self.tasks[last])

    def add(self, task_id, description):
        task = {"id": task_id, "description": description, "is_deleted": False}
        self.tasks[task_id] = task


@pytest.fixture
def server():
    return FakeTodoist()


@pytest.fixture
def todoist(server):
    return Todoist(server)


def test_create_find_verify_and_undo(server, todoist):
    action = todoist.create_task_action()
    assert action.find_existing("run-1") is None

    external_id = action.do(DATA, "run-1")
    assert action.find_existing("run-1") == external_id
    assert action.verify(external_id)

    action.undo(external_id)
    assert not action.verify(external_id)
    action.undo(external_id)  # 이미 지워졌어도 성공이다


def test_what_is_sent(server, todoist):
    data = {
        "title": "집보기 확인",
        "description": "- [ ] 근저당 확인",
        "due": "2026-12-26T11:00:00+09:00",
        "priority": 4,
    }
    todoist.create(data, "run-1")
    todoist.create(data, "run-1")

    first, second = server.commands
    assert (first["uuid"], first["temp_id"]) == (second["uuid"], second["temp_id"])
    assert len(server.tasks) == 1  # 같은 실행이 두 번 보내도 하나다
    assert first["type"] == "item_add"
    assert first["args"] == {
        "content": "집보기 확인",
        "description": "- [ ] 근저당 확인\nrun:run-1",
        "due": {"date": "2026-12-26T02:00:00.000000Z", "timezone": "Asia/Seoul"},
        "priority": 4,
    }


def test_project_and_labels(monkeypatch, server):
    monkeypatch.setenv("TODOIST_TOKEN", "token")
    monkeypatch.setenv("TODOIST_PROJECT_ID", "project-1")
    todoist = open_todoist()
    monkeypatch.setattr(todoist, "session", server)

    todoist.create({**DATA, "labels": ["dog"]}, "run-1")

    args = server.commands[0]["args"]
    assert (args["project_id"], args["labels"]) == ("project-1", ["dog"])


def test_optional_fields_are_left_out(server, todoist):
    todoist.create(DATA, "run-1")
    todoist.create({**DATA, "due": "2026-12-26"}, "run-2")
    todoist.create({**DATA, "due": "2026-12-26T11:00:00"}, "run-3")

    first, day, naive = [command["args"] for command in server.commands]
    assert first == {"content": DATA["title"], "description": "run:run-1"}
    assert day["due"] == {"date": "2026-12-26"}
    assert naive["due"]["date"] == "2026-12-26T02:00:00.000000Z"


@pytest.mark.parametrize(
    "bad", [{"due": "내일"}, {"due": "SECRET-DUE"}, {"due": 20261226}, {"title": ""}]
)
def test_bad_input_is_rejected_before_sending(server, todoist, bad):
    with pytest.raises(RejectedError) as caught:
        todoist.create({**DATA, **bad}, "run-1")
    assert server.sent == []
    assert "SECRET" not in str(caught.value)


def test_lost_answer_does_not_make_two(server, todoist):
    server.faults = [ReadTimeout]

    assert todoist.create(DATA, "run-1") == "task1"
    assert server.sent == ["POST", "GET"]  # 다시 만들지 않고 조회만 했다


@pytest.mark.parametrize("fault", [ConnectTimeout, 503, 429])
def test_not_delivered_is_sent_once_more(server, todoist, fault):
    server.faults = [fault]

    assert todoist.create(DATA, "run-1") == "task1"
    assert server.sent == ["POST", "GET", "POST"]
    assert server.commands[0]["uuid"] == server.commands[-1]["uuid"]


def test_resent_write_is_recorded_as_one_retry(monkeypatch, server, todoist):
    details = []
    monkeypatch.setattr(
        store, "record_tool", lambda _, __, detail: details.append(detail)
    )
    server.faults = [ConnectTimeout, 503]  # 보내기, 있는지 읽기
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    runner = Runner([], db=lambda: nullcontext())

    create = partial(todoist.create, DATA, "run-1")
    runner._call(uuid4(), "todo.create_task", "", "do", create)

    assert [(d["retries"], d["read_retries"]) for d in details] == [(1, 1)]


def test_gives_up_after_second_try(server, todoist):
    server.faults = [503, None, 503, None]

    with pytest.raises(ResultUnknownError):
        todoist.create(DATA, "run-1")
    assert server.sent == ["POST", "GET", "POST", "GET"]


def test_rejected_with_200(server, todoist):
    server.reject = True

    with pytest.raises(RejectedError):
        todoist.create(DATA, "run-1")
    assert server.sent == ["POST"]


@pytest.mark.parametrize("status", [400, 401, 403])
def test_rejection_after_unknown_is_still_unknown(server, todoist, status):
    server.faults = [ConnectTimeout, None, status]

    with pytest.raises(ResultUnknownError):
        todoist.create(DATA, "run-1")


def test_command_rejection_after_unknown_is_still_unknown(server, todoist):
    server.reject = True
    server.faults = [ConnectTimeout]

    with pytest.raises(ResultUnknownError):
        todoist.create(DATA, "run-1")


def test_unreadable_answer_is_unknown_not_rejected(monkeypatch, server, todoist):
    handle = server.handle

    def empty_sync(method, last, data, params):
        response = handle(method, last, data, params)
        return answer(200) if last == "sync" else response

    monkeypatch.setattr(server, "handle", empty_sync)

    assert todoist.create(DATA, "run-1") == "task1"  # 조회해서 찾는다
    assert server.sent == ["POST", "GET"]


def test_cannot_look_up_after_lost_answer_does_not_resend(server, todoist):
    server.faults = [ReadTimeout, 500, 500, 500]

    with pytest.raises(LookupUnavailable):
        todoist.create(DATA, "run-1")
    assert server.sent.count("POST") == 1


def test_finds_on_a_later_page(server, todoist):
    server.page_size = 2
    for number in range(5):
        server.add(f"other{number}", "남의 할 일")
    server.add("mine", "메모\nrun:run-1")

    assert todoist.find("run-1") == "mine"
    assert server.sent == ["GET"] * 3


def test_failed_middle_page_is_not_missing(server, todoist):
    server.page_size = 1
    server.add("a", "")
    server.add("b", "")
    server.add("mine", "run:run-1")
    server.faults = [None, 500, 500, 500]

    with pytest.raises(LookupUnavailable):
        todoist.find("run-1")


def test_endless_pages_stop(monkeypatch, server, todoist):
    page = answer(200, {"results": [], "next_cursor": "same"})
    monkeypatch.setattr(server, "handle", lambda *args: page)

    with pytest.raises(LookupUnavailable):
        todoist.find("run-1")


def test_empty_description_is_skipped(server, todoist):
    server.add("other", None)

    assert todoist.find("run-1") is None


def test_similar_marker_is_not_the_same(server, todoist):
    server.add("ten", "run:x:10")
    server.add("longer", "run:x:1 그리고")

    assert todoist.find("x:1") is None


def test_deleted_flag_means_missing(server, todoist):
    server.add("a", "")
    server.tasks["a"]["is_deleted"] = True

    assert not todoist.exists("a")


@pytest.mark.parametrize("status", [401, 403])
def test_no_permission(server, todoist, status):
    server.faults = [status] * 4

    with pytest.raises(RejectedError):
        todoist.create(DATA, "run-1")
    with pytest.raises(LookupUnavailable):
        todoist.find("run-1")
    with pytest.raises(LookupUnavailable):
        todoist.exists("a")
    with pytest.raises(RejectedError):
        todoist.delete("a")
    assert server.tasks == {}


def test_lost_delete_is_unknown(server, todoist):
    server.faults = [ReadTimeout]

    with pytest.raises(ResultUnknownError):
        todoist.delete("a")


def test_errors_do_not_contain_task_text(server, todoist):
    server.reject = True

    with pytest.raises(RejectedError) as caught:
        todoist.create({"title": "비밀 제목"}, "run-1")
    assert "비밀" not in str(caught.value)


def test_token_is_sent_as_bearer(monkeypatch):
    monkeypatch.setenv("TODOIST_TOKEN", "test-token")

    assert open_todoist().session.headers["Authorization"] == "Bearer test-token"


@pytest.mark.parametrize("fault", [ConnectTimeout, ReadTimeout, 429, 500, 503])
def test_short_failure_is_read_again_after_a_wait(server, todoist, waits, fault):
    server.faults = [fault]

    assert todoist.find("run-1") is None
    assert server.sent == ["GET"] * 2 and waits == [1]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_clear_answer_is_not_read_again(server, todoist, waits, status):
    server.faults = [status]

    with pytest.raises(LookupUnavailable):
        todoist.find("run-1")
    assert server.sent == ["GET"] and waits == []


def test_write_is_not_sent_again_or_waited_for(server, todoist, waits):
    server.faults = [500]

    with pytest.raises(ResultUnknownError):
        todoist.delete("a")
    assert server.sent == ["DELETE"] and waits == []
