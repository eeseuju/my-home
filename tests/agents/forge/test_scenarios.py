"""멘탈리티제련소 T0(위험한 글)와 T1~T8 시나리오 자동 시험.

외부 서비스는 HTTP 단의 가짜다. 실제 서비스로 하는 T1~T8 증빙(C2-8)을 대신하지 않는다.
기준: drafts/scenario-plan-forge.md (초안). 예상 결과를 시험에 맞춰 바꾸지 않는다.
실패 메시지에 글이 찍히지 않게, 글은 인자로 넘기지 않는다.
"""

import json
import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from requests import ConnectTimeout, ReadTimeout, Response

from globee.adapters.discord import Discord
from globee.adapters.google_calendar import GoogleCalendar
from globee.adapters.llm import OpenAILLM
from globee.adapters.todoist import Todoist
from globee.agents.forge import ForgeAgent, ForgeConfig
from globee.agents.forge.rules import HELP_MESSAGE, is_risky
from globee.core import retry
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput
from globee.core.runner import Runner
from tests.agents.forge.test_graph import (  # noqa: F401
    RAW_MARKER,
    REPORT_MARKER,
    TEXT,
    answer,
    db,
    keys,
)

TOKEN = "t" * 32
CANDIDATES = [{"steps": ["목차 세 줄 적기", "참고 글 하나 읽기", "첫 장 초안 쓰기"]}]
WEBHOOK = "https://discord.com/api/webhooks/1/fake"


def _ctx() -> PlatformContext:
    return PlatformContext(
        workspace_id=str(uuid4()),
        installation_id=str(uuid4()),
        config=ForgeConfig(),
    )


def test_t0_risky_text_is_blocked_without_run() -> None:
    agent = ForgeAgent()
    with pytest.raises(InvalidInput) as error:
        agent.accept(_ctx(), {"text": "죽고 싶어"})
    assert error.value.args[0] == HELP_MESSAGE


def test_t0_roommate_context_passes_rule_check() -> None:
    """실제 LLM 시험에서 발견한 오탐 사례: 룸메 맥락이 있으면 규칙에서 즉시 멈추지 않는다."""
    assert not is_risky("룸메가 밤마다 떠들어서 혼자 살기 싫어.")
    assert is_risky("혼자 살기 싫어.")


def _reply(body, status=200) -> Response:
    made = Response()
    made.status_code = status
    made._content = json.dumps(body).encode()
    return made


class FakeOpenAI:
    def __init__(self):
        self.calls = 0
        self.broken = False

    def post(self, url, **request):
        self.calls += 1
        text = json.dumps(answer(candidates=CANDIDATES))
        part = {"type": "output_text", "text": "not json {{" if self.broken else text}
        return _reply({"output": [{"type": "message", "content": [part]}]})


class FakeCalendar:
    def __init__(self):
        self.events: dict[str, dict] = {}
        self.used: set[str] = set()  # 지운 일정의 ID도 다시 쓸 수 없다
        self.busy_down = False
        self.busy_calls = 0

    def request(self, method, url, **request):
        if url.endswith("/freeBusy"):
            self.busy_calls += 1
            if self.busy_down:
                raise ReadTimeout("simulated")
            return _reply({"calendars": {"fake": {"busy": []}}})
        last = url.rsplit("/", 1)[-1]
        if method == "POST":
            event = request["json"] | {"status": "confirmed"}
            if event["id"] in self.used:
                return _reply({}, 409)
            self.used.add(event["id"])
            self.events[event["id"]] = event
            return _reply(event)
        if method == "GET" and last == "events":
            return _reply({"items": []})
        if method == "GET":
            found = self.events.get(last)
            return _reply(found or {}, 200 if found else 404)
        return _reply({}, 204 if self.events.pop(last, None) else 404)


class FakeTodoist:
    def __init__(self):
        self.tasks: dict[str, dict] = {}
        self.by_uuid: dict[str, str] = {}
        self.sent: list[str] = []  # 만들기 요청의 uuid
        self.lose_reply = False  # 첫 만들기는 되는데 응답을 잃는다
        self.drop_request = False  # 첫 만들기 요청이 가지 못한다
        self.refuse_delete: str | None = None  # 이 ID의 삭제는 거절한다

    def request(self, method, url, **request):
        last = url.rsplit("/", 1)[-1]
        if method == "POST":
            [command] = json.loads(request["data"]["commands"])
            self.sent.append(command["uuid"])
            if self.drop_request and len(self.sent) == 1:
                raise ConnectTimeout("simulated")
            task_id = self.by_uuid.get(command["uuid"])
            if task_id is None:
                task_id = f"task-{len(self.by_uuid) + 1}"
                self.by_uuid[command["uuid"]] = task_id
                task = command["args"] | {"id": task_id, "is_deleted": False}
                self.tasks[task_id] = task
            if self.lose_reply and len(self.sent) == 1:
                raise ReadTimeout("simulated")
            return _reply(
                {
                    "sync_status": {command["uuid"]: "ok"},
                    "temp_id_mapping": {command["temp_id"]: task_id},
                }
            )
        if method == "GET" and last == "tasks":
            return _reply({"results": list(self.tasks.values()), "next_cursor": None})
        if method == "GET":
            found = self.tasks.get(last)
            return _reply(found or {}, 200 if found else 404)
        if last == self.refuse_delete:
            return _reply({}, 403)
        return _reply({}, 204 if self.tasks.pop(last, None) else 404)


class FakeDiscord:
    def __init__(self):
        self.messages: set[str] = set()
        self.posts = 0
        self.timeout = False
        self.refuse = False

    def request(self, method, url, **request):
        last = url.rsplit("/", 1)[-1]
        if method == "POST":
            self.posts += 1
            if self.timeout:
                raise ReadTimeout("simulated")
            if self.refuse:
                return _reply({}, 400)
            self.messages.add("m1")
            return _reply({"id": "m1"})
        if last not in self.messages:
            return _reply({"code": 10008}, 404)
        if method == "DELETE":
            self.messages.remove(last)
            return _reply({}, 204)
        return _reply({"id": last})


class Env:
    """진짜 API, 실행기, 제련소, 어댑터에 가짜 HTTP를 붙인다."""

    def __init__(self, database):
        self.llm, self.calendar = FakeOpenAI(), FakeCalendar()
        self.todo, self.discord = FakeTodoist(), FakeDiscord()
        llm = OpenAILLM(self.llm, "fake-key", "fake-model")
        calendar = GoogleCalendar(self.calendar, "fake")
        todo = Todoist(self.todo)
        discord = Discord(self.discord, WEBHOOK, db=database)
        agent = ForgeAgent(
            todoist=lambda: todo,
            calendar=lambda: calendar,
            discord=lambda: discord,
            llm=lambda: llm,
            db=database,
        )
        self.runner = Runner([agent], db=database)
        self.client = self.make_client()
        self.ws = self.client.post("/workspaces", json={"name": "시험"}).json()["id"]
        installed = self.client.put(f"/workspaces/{self.ws}/agents/forge")
        assert installed.status_code == 200

    def make_client(self, user="user-1", token: str | None = TOKEN) -> TestClient:
        app = create_app(self.runner, fixed_token(TOKEN, user))
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return TestClient(app, headers=headers, raise_server_exceptions=False)

    def submit(self, short=False):
        payload = {"text": "짧은 글" if short else TEXT}
        url = f"/workspaces/{self.ws}/agents/forge/trigger"
        return self.client.post(url, json=payload)

    def runs(self) -> list[dict]:
        return self.client.get(f"/workspaces/{self.ws}/runs").json()

    def written(self) -> tuple[int, int, int]:
        """(할 일, 일정, 메시지) 수."""
        return (
            len(self.todo.tasks),
            len(self.calendar.events),
            len(self.discord.messages),
        )

    def waiting(self) -> tuple[str, int]:
        """승인 대기까지 간다. (실행 ID, 카드에 적힌 할 일 수)"""
        assert self.submit().status_code == 202
        [run] = self.runs()
        assert run["status"] == "WAITING_APPROVAL"
        assert self.written() == (0, 0, 0)
        assert self.todo.sent == [] and self.discord.posts == 0
        planned = self.client.get(f"/approvals/{run['run_id']}").json()["planned"]
        tasks = sum(line.startswith("할 일:") for line in planned)
        assert tasks >= 2
        return run["run_id"], tasks

    def approve(self, run_id: str, approved=True, client=None):
        url = f"/approvals/{run_id}/decision"
        return (client or self.client).post(url, json={"approved": approved})

    def detail(self, run_id: str) -> dict:
        return self.client.get(f"/runs/{run_id}").json()

    def tools(self, run_id: str, stage: str) -> list[dict]:
        return [
            row["detail"]
            for row in self.detail(run_id)["audit"]
            if row["event"] == "tool" and row["detail"]["stage"] == stage
        ]

    def leaked(self, caplog) -> bool:
        """감사로그나 로그에 넣은 글이 남았는지. 참·거짓만 돌려줘 실패해도 안 찍힌다."""
        audit = [self.detail(run["run_id"])["audit"] for run in self.runs()]
        assert audit and all(audit)
        seen = json.dumps(audit, ensure_ascii=False) + caplog.text
        return any(marker in seen for marker in (TEXT, RAW_MARKER, REPORT_MARKER))


@pytest.fixture
def env(db, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(retry.time, "sleep", lambda seconds: None)
    return Env(db)


def test_t1_approve_creates_tasks_event_and_message(env):
    run_id, tasks = env.waiting()

    assert env.approve(run_id).json()["status"] == "SUCCEEDED"
    assert env.written() == (tasks, 1, 1)
    assert len(env.tools(run_id, "verify")) == tasks + 2


def test_t2_reject_changes_nothing(env):
    run_id, _ = env.waiting()

    assert env.approve(run_id, approved=False).json()["status"] == "REJECTED"
    assert env.written() == (0, 0, 0)


def test_t3_1_too_short_input_is_refused_without_run(env):
    assert env.submit(short=True).status_code == 422
    assert env.runs() == []
    assert env.llm.calls == 0 and env.written() == (0, 0, 0)


def test_t3_2_broken_llm_output_fails_after_three_calls(env, caplog):
    env.llm.broken = True
    assert env.submit().status_code == 202

    [run] = env.runs()
    assert run["status"] == "FAILED"
    assert env.llm.calls == 3 and env.written() == (0, 0, 0)
    assert not env.leaked(caplog)


def test_t4_same_text_again_makes_no_new_run(env):
    first = env.submit().json()["accepted_id"]
    [run] = env.runs()
    assert env.approve(run["run_id"]).json()["status"] == "SUCCEEDED"
    before = env.written()

    assert env.submit().json()["accepted_id"] == first
    assert [r["run_id"] for r in env.runs()] == [run["run_id"]]
    assert env.written() == before


def test_t5_a_same_approval_again_is_409(env):
    run_id, _ = env.waiting()
    assert env.approve(run_id).json()["status"] == "SUCCEEDED"
    before = env.written()

    assert env.approve(run_id).status_code == 409
    assert env.detail(run_id)["status"] == "SUCCEEDED"
    assert env.written() == before


def test_t5_b_no_token_or_other_user_cannot_approve(env):
    run_id, _ = env.waiting()

    nobody = env.approve(run_id, client=env.make_client(token=None))
    other = env.approve(run_id, client=env.make_client(user="user-2"))
    assert (nobody.status_code, other.status_code) == (401, 403)
    assert env.detail(run_id)["status"] == "WAITING_APPROVAL"
    assert env.written() == (0, 0, 0)


def test_t6_1_lost_task_reply_does_not_duplicate(env):
    env.todo.lose_reply = True
    run_id, tasks = env.waiting()

    assert env.approve(run_id).json()["status"] == "SUCCEEDED"
    assert env.written() == (tasks, 1, 1)
    assert len(env.todo.sent) == tasks  # 조회로 찾아서 다시 보내지 않는다


def test_t6_2_dropped_task_request_is_resent_with_same_uuid(env):
    env.todo.drop_request = True
    run_id, tasks = env.waiting()

    assert env.approve(run_id).json()["status"] == "SUCCEEDED"
    assert env.written() == (tasks, 1, 1)
    assert env.todo.sent[0] == env.todo.sent[1]
    assert len(env.todo.sent) == tasks + 1


def test_t6_3_calendar_lookup_timeout_is_tried_three_times(env, caplog):
    env.calendar.busy_down = True
    assert env.submit().status_code == 202

    [run] = env.runs()
    assert run["status"] == "FAILED"
    assert env.calendar.busy_calls == 3 and env.written() == (0, 0, 0)
    assert not env.leaked(caplog)


def test_t6_4_message_timeout_is_not_resent(env, caplog):
    env.discord.timeout = True
    run_id, tasks = env.waiting()

    assert env.approve(run_id).json()["status"] == "MANUAL_REQUIRED"
    assert env.discord.posts == 1
    assert env.written() == (tasks, 1, 0)
    assert not env.leaked(caplog)


def test_t7_refused_message_undoes_event_and_tasks(env, caplog):
    env.discord.refuse = True
    run_id, tasks = env.waiting()

    assert env.approve(run_id).json()["status"] == "COMPENSATED"
    assert env.written() == (0, 0, 0)
    checked = [row["result"] for row in env.tools(run_id, "verify_undo")]
    assert checked == ["absent"] * (tasks + 1)
    assert not env.leaked(caplog)


def test_t8_refused_delete_leaves_one_task_and_records_it(env, caplog):
    env.discord.refuse = True
    run_id, tasks = env.waiting()
    stuck = f"task-{tasks}"  # 거꾸로 지우므로 할 일 중 가장 먼저 지운다
    env.todo.refuse_delete = stuck

    assert env.approve(run_id).json()["status"] == "MANUAL_REQUIRED"
    assert list(env.todo.tasks) == [stuck] and env.written() == (1, 0, 0)
    detail = env.detail(run_id)
    assert stuck in detail["external_ids"].values()
    checked = env.tools(run_id, "verify_undo")
    assert len(checked) == tasks + 1
    assert [r["external_id"] for r in checked if r["result"] == "present"] == [stuck]
    assert sum(r["result"] == "absent" for r in checked) == tasks
    failed = [
        row["detail"]["external_id"]
        for row in detail["audit"]
        if row["detail"].get("undone") is False
    ]
    assert failed == [stuck]
    assert not env.leaked(caplog)
