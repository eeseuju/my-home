from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from globee.core import store
from globee.core.affinity import SNACK
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.contract import AgentConfig, Question
from globee.core.errors import InvalidInput
from globee.core.models import AgentInstallation, Approval, Run, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def make_client(session, agent):
    """서버를 새로 켜는 함수. user를 바꾸면 다른 사람이 된다."""

    def _make(user="user-1", token=TOKEN):
        runner = Runner([agent], db=lambda: nullcontext(session))
        return TestClient(
            create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {token}"},
            raise_server_exceptions=False,
        )

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def ws(client, install):
    install()
    [globe] = client.get("/workspaces").json()
    return globe["id"]


@pytest.fixture
def run_id(client, ws):
    sent = client.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "안녕"})
    assert sent.status_code == 202
    [run] = client.get(f"/workspaces/{ws}/runs?status=WAITING_APPROVAL").json()
    return run["run_id"]


def check(response, status, code, run_id=None):
    assert response.status_code == status
    body = response.json()
    assert (body["code"], body["run_id"]) == (code, run_id)
    assert set(body) == {"code", "message", "run_id"}


def test_submit_and_approve(session, client, agent, ws, run_id):
    card = client.get(f"/approvals/{run_id}").json()
    assert (card["run_id"], card["title"]) == (run_id, "연습 승인")
    assert agent.external == {}  # 승인 전에는 아무것도 없다

    url = f"/approvals/{run_id}/decision"
    done = client.post(url, json={"approved": True})
    assert done.json() == {"run_id": run_id, "status": "SUCCEEDED"}
    assert len(agent.external) == 1
    assert session.scalar(select(Approval.decided_by)) == "user-1"

    check(client.post(url, json={"approved": True}), 409, "ALREADY_DECIDED", run_id)
    check(client.get(f"/approvals/{run_id}"), 409, "ALREADY_DECIDED", run_id)
    assert len(agent.external) == 1
    assert client.get(f"/workspaces/{ws}/runs?status=WAITING_APPROVAL").json() == []


def test_reject(client, agent, run_id):
    done = client.post(f"/approvals/{run_id}/decision", json={"approved": False})
    assert done.json()["status"] == "REJECTED"
    assert agent.external == {}


def test_token_is_required(make_client, ws, run_id):
    stranger = make_client(token="x" * 32)
    calls = [
        stranger.get("/workspaces"),
        stranger.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "a"}),
        stranger.get(f"/workspaces/{ws}/runs"),
    ]
    for response in calls:
        check(response, 401, "UNAUTHORIZED")
    check(stranger.get(f"/approvals/{run_id}"), 401, "UNAUTHORIZED", run_id)
    decision = stranger.post(f"/approvals/{run_id}/decision", json={"approved": True})
    check(decision, 401, "UNAUTHORIZED", run_id)

    del stranger.headers["Authorization"]
    check(stranger.get("/workspaces"), 401, "UNAUTHORIZED")


def test_other_users_globe_is_forbidden(make_client, client, agent, ws, run_id):
    other = make_client(user="user-2")
    assert other.get("/workspaces").json() == []
    trigger = other.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "a"})
    check(trigger, 403, "FORBIDDEN")
    check(other.get(f"/workspaces/{ws}/runs"), 403, "FORBIDDEN")
    check(other.get(f"/approvals/{run_id}"), 403, "FORBIDDEN", run_id)
    for approved in (True, False):
        body = {"approved": approved}
        decision = other.post(f"/approvals/{run_id}/decision", json=body)
        check(decision, 403, "FORBIDDEN", run_id)
    assert client.get(f"/approvals/{run_id}").status_code == 200  # 아직 대기 중이다
    assert agent.external == {}


def test_missing_things(client, ws):
    nothing = str(uuid4())
    check(client.get(f"/workspaces/{nothing}/runs"), 404, "NOT_FOUND")
    check(client.get(f"/approvals/{nothing}"), 404, "NOT_FOUND", nothing)
    trigger = client.post(f"/workspaces/{ws}/agents/dog/trigger", json={"text": "a"})
    check(trigger, 404, "NOT_FOUND")


def test_bad_input_is_not_echoed(client, ws, run_id):
    url = f"/workspaces/{ws}/agents/fake/trigger"
    check(client.post(url, json={"text": " "}), 422, "INVALID_INPUT")
    wrong = client.post(url, json="비밀 원문")
    check(wrong, 422, "INVALID_INPUT")
    assert "비밀 원문" not in wrong.text
    for approved in ("글쎄", "yes", 1):  # true와 false만 받는다
        body = {"approved": approved}
        decision = client.post(f"/approvals/{run_id}/decision", json=body)
        check(decision, 422, "INVALID_INPUT", run_id)


def test_unsavable_letters_keep_waiting(client, agent, run_id):
    body = {"approved": True, "reason": "비밀 원문\x00"}
    decision = client.post(f"/approvals/{run_id}/decision", json=body)
    check(decision, 422, "INVALID_INPUT", run_id)
    assert client.get(f"/approvals/{run_id}").status_code == 200  # 아직 대기 중이다
    assert agent.external == {}


def test_broken_letters_are_refused(monkeypatch, client, agent, ws):
    # 탐지견처럼 글을 바이트로 바꾸는 에이전트
    monkeypatch.setattr(agent, "accept", lambda ctx, payload: payload["text"].encode())
    trigger = client.post(
        f"/workspaces/{ws}/agents/fake/trigger",
        content='{"text": "\\ud800"}',
        headers={"Content-Type": "application/json"},
    )
    check(trigger, 422, "INVALID_INPUT")


def test_trigger_leaves_scheduled_agent_to_scheduler(monkeypatch, client, agent, ws):
    # 탐지견처럼 접수할 때 스스로 실행하지 않는 에이전트
    monkeypatch.setattr(agent, "run_on_accept", False)
    client.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "안녕"})

    assert client.get(f"/workspaces/{ws}/runs").json() == []


def test_two_globes_do_not_mix(client, install, ws, run_id):
    install("KANT")
    [kant] = [g["id"] for g in client.get("/workspaces").json() if g["id"] != ws]
    assert client.get(f"/workspaces/{kant}/runs").json() == []

    for globe in (kant, ws):
        client.post(f"/workspaces/{globe}/agents/fake/trigger", json={"text": "안녕"})
    assert len(client.get(f"/workspaces/{kant}/runs").json()) == 1
    assert len(client.get(f"/workspaces/{ws}/runs").json()) == 2


def test_late_approval_expires(session, client, agent, run_id):
    session.execute(update(Approval).values(expires_at=func.now()))
    done = client.post(f"/approvals/{run_id}/decision", json={"approved": True})
    assert done.json()["status"] == "EXPIRED"
    assert agent.external == {}


def test_agent_missing_in_code(session, client, ws):
    session.execute(update(AgentInstallation).values(agent="workout"))
    trigger = client.post(f"/workspaces/{ws}/agents/workout/trigger", json={})
    check(trigger, 422, "INVALID_INPUT")


def test_after_restart_only_reject_works(make_client, agent, run_id):
    restarted = make_client()
    url = f"/approvals/{run_id}/decision"
    check(restarted.get(f"/approvals/{run_id}"), 409, "RESUME_UNAVAILABLE", run_id)
    approve = restarted.post(url, json={"approved": True})
    check(approve, 409, "RESUME_UNAVAILABLE", run_id)
    assert restarted.post(url, json={"approved": False}).json()["status"] == "REJECTED"
    assert agent.external == {}


def test_server_error_hides_details(monkeypatch, client, run_id):
    def broken(run_id):
        raise RuntimeError("비밀 원문")

    monkeypatch.setattr(Runner, "card", lambda self, run_id: broken(run_id))
    response = client.get(f"/approvals/{run_id}")
    check(response, 500, "INTERNAL", run_id)
    assert "비밀 원문" not in response.text


def test_short_token_is_refused():
    with pytest.raises(ValueError):
        fixed_token("your-test-token", user="user-1")


def test_agents_and_settings(session, client, ws):
    url = f"/workspaces/{ws}/agents"
    [shown] = client.get(url).json()
    # 직접 정하지 않은 칸은 기본값으로 보인다
    assert (shown["name"], shown["title"], shown["enabled"]) == ("fake", "연습용", True)
    assert shown["config"]["prefix"] == "[연습]"

    changed = client.patch(f"{url}/fake", json={"config": {"prefix": "[새]"}})
    assert changed.json()["config"]["prefix"] == "[새]"
    assert client.get(url).json() == [changed.json()]

    off = client.patch(f"{url}/fake", json={"enabled": False}).json()
    assert (off["enabled"], off["config"]["prefix"]) == (False, "[새]")
    assert session.scalar(select(AgentInstallation.config)) == {"prefix": "[새]"}


def test_waiting_run_keeps_what_the_card_showed(client, agent, ws, run_id):
    client.patch(f"/workspaces/{ws}/agents/fake", json={"config": {"prefix": "[새]"}})
    client.post(f"/approvals/{run_id}/decision", json={"approved": True})
    assert [note["title"] for note in agent.external.values()] == ["[연습] 안녕"]


def test_new_settings_are_used(client, agent, ws):
    client.patch(f"/workspaces/{ws}/agents/fake", json={"config": {"prefix": "[새]"}})
    client.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "안녕"})
    [run] = client.get(f"/workspaces/{ws}/runs").json()
    client.post(f"/approvals/{run['run_id']}/decision", json={"approved": True})
    assert [note["title"] for note in agent.external.values()] == ["[새] 안녕"]


@pytest.mark.parametrize(
    "body",
    [
        {"config": {"prefix": "비밀 원문이 열 글자를 넘는다"}},
        {"config": {"비밀 원문": 1}},
        {"config": {"prefix": None}},
        {"enabled": "yes"},
        {"enable": False},
    ],
)
def test_bad_settings_change_nothing(client, ws, body):
    url = f"/workspaces/{ws}/agents"
    before = client.get(url).json()
    response = client.patch(f"{url}/fake", json={"enabled": False} | body)
    check(response, 422, "INVALID_INPUT")
    assert "비밀 원문" not in response.text
    assert client.get(url).json() == before


def test_unsavable_setting_is_refused(client, ws):
    body = {"config": {"prefix": "\x00"}}
    response = client.patch(f"/workspaces/{ws}/agents/fake", json=body)
    check(response, 422, "INVALID_INPUT")


def test_missing_required_setting(monkeypatch, client, agent, ws):
    class Needs(BaseModel):
        location: str

    monkeypatch.setattr(agent, "config_model", Needs)
    url = f"/workspaces/{ws}/agents"
    trigger = client.post(f"{url}/fake/trigger", json={"text": "안녕"})
    check(trigger, 422, "INVALID_INPUT")
    assert "location" in trigger.json()["message"]
    assert client.get(url).json()[0]["config"] == {}  # 비어 있어도 목록은 보인다

    client.patch(f"{url}/fake", json={"config": {"location": "서울"}})
    assert client.post(f"{url}/fake/trigger", json={"text": "안녕"}).status_code == 202


def test_removed_setting_does_not_block_changes(
    monkeypatch, session, client, agent, ws
):
    class Strict(BaseModel):
        model_config = ConfigDict(extra="forbid")
        prefix: str = "[연습]"

    monkeypatch.setattr(agent, "config_model", Strict)
    session.execute(update(AgentInstallation).values(config={"old": 1}))
    body = {"config": {"prefix": "[새]"}}
    changed = client.patch(f"/workspaces/{ws}/agents/fake", json=body)
    assert changed.json()["config"] == {"prefix": "[새]"}


def test_turning_off_expires_waiting_runs(make_client, session, agent, client, ws):
    runner = Runner([agent], db=lambda: nullcontext(session))
    client.post(f"/workspaces/{ws}/agents/fake/trigger", json={"text": "안녕"})
    assert runner.expire_approvals() == []

    client.patch(f"/workspaces/{ws}/agents/fake", json={"enabled": False})
    [expired] = runner.expire_approvals()
    [run] = client.get(f"/workspaces/{ws}/runs").json()
    assert (run["run_id"], run["status"]) == (str(expired), "EXPIRED")
    missing = str(uuid4())
    check(client.get(f"/runs/{missing}"), 404, "NOT_FOUND", missing)
    assert agent.external == {}


def test_run_detail(client, run_id):
    client.post(f"/approvals/{run_id}/decision", json={"approved": True})
    run = client.get(f"/runs/{run_id}").json()
    assert (run["agent"], run["status"], run["errors"]) == ("fake", "SUCCEEDED", [])
    assert list(run["external_ids"]) == ["fake.create_note:"]
    assert [r["to_status"] for r in run["audit"] if r["event"] == "status"] == [
        "VALIDATED",
        "PLANNED",
        "WAITING_APPROVAL",
        "EXECUTING",
        "SUCCEEDED",
    ]


def test_run_detail_shows_tool_calls(client, run_id):
    client.post(f"/approvals/{run_id}/decision", json={"approved": True})

    audit = client.get(f"/runs/{run_id}").json()["audit"]
    calls = [row["detail"]["stage"] for row in audit if row["event"] == "tool"]
    assert calls == ["find_existing", "do", "verify"]
    assert {row["node"] for row in audit if row["event"] == "tool"} == {"execute"}


def test_runs_by_agent(client, ws, run_id):
    url = f"/workspaces/{ws}/runs"
    assert len(client.get(url, params={"agent": "fake"}).json()) == 1
    assert client.get(url, params={"agent": "dog"}).json() == []


def test_new_paths_are_protected(make_client, ws, run_id):
    def calls(who):
        return [
            who.get(f"/workspaces/{ws}/agents"),
            who.patch(f"/workspaces/{ws}/agents/fake", json={"enabled": False}),
            who.get(f"/runs/{run_id}"),
        ]

    expected = [None, None, run_id]
    for response, run in zip(calls(make_client(token="x" * 32)), expected, strict=True):
        check(response, 401, "UNAUTHORIZED", run)
    for response, run in zip(calls(make_client(user="user-2")), expected, strict=True):
        check(response, 403, "FORBIDDEN", run)
    assert make_client().get(f"/workspaces/{ws}/agents").json()[0]["enabled"]


def expire(session, client, run_id):
    session.execute(update(Approval).values(expires_at=func.now()))
    done = client.post(f"/approvals/{run_id}/decision", json={"approved": True})
    assert done.json()["status"] == "EXPIRED"


def test_retry_makes_one_new_run_that_needs_approval(
    session, client, agent, ws, run_id
):
    url = f"/runs/{run_id}/retry"
    expire(session, client, run_id)

    first = client.post(url).json()
    assert first["run_id"] != run_id and first["status"] == "WAITING_APPROVAL"
    assert client.post(url).json() == first  # 두 번 눌러도 하나다
    assert len(client.get(f"/workspaces/{ws}/runs").json()) == 2
    assert agent.external == {}  # 승인 전에는 아무것도 없다

    decision = f"/approvals/{first['run_id']}/decision"
    assert (
        client.post(decision, json={"approved": True}).json()["status"] == "SUCCEEDED"
    )
    assert client.post(url).json()["status"] == "SUCCEEDED"  # 새로 만들지 않는다
    assert len(agent.external) == 1
    check(
        client.post(f"/runs/{first['run_id']}/retry"),
        409,
        "NOT_RETRYABLE",
        first["run_id"],
    )


@pytest.mark.parametrize("status", list(RunStatus))
def test_retry_only_from_states_with_nothing_left(session, client, ws, run_id, status):
    session.execute(update(Run).values(status=status))

    response = client.post(f"/runs/{run_id}/retry")
    if status in ("FAILED", "COMPENSATED", "EXPIRED"):
        assert response.json()["status"] == "WAITING_APPROVAL"
    else:
        check(response, 409, "NOT_RETRYABLE", run_id)
        assert len(client.get(f"/workspaces/{ws}/runs").json()) == 1


def test_retry_is_refused_while_turned_off(session, client, ws, run_id):
    expire(session, client, run_id)
    client.patch(f"/workspaces/{ws}/agents/fake", json={"enabled": False})

    check(client.post(f"/runs/{run_id}/retry"), 422, "INVALID_INPUT", run_id)
    assert len(client.get(f"/workspaces/{ws}/runs").json()) == 1


def test_retry_needs_the_owner(make_client, session, client, run_id):
    expire(session, client, run_id)

    other = make_client(user="user-2")
    check(other.post(f"/runs/{run_id}/retry"), 403, "FORBIDDEN", run_id)


def test_retry_without_saved_item(session, client, agent, run_id, make_client):
    expire(session, client, run_id)
    agent.inbox.clear()

    restarted = make_client()  # 멈춘 지점이 메모리에 있어 다시 켜면 없다
    check(restarted.post(f"/runs/{run_id}/retry"), 409, "RETRY_UNAVAILABLE", run_id)


def test_first_globe_and_install(session, client, make_client):
    made = client.post("/workspaces", json={"name": " 나의 방 "})
    assert made.status_code == 201
    ws = made.json()["id"]
    assert client.get("/workspaces").json() == [{"id": ws, "name": "나의 방"}]
    assert session.scalar(select(Workspace.owner_user_id)) == "user-1"

    url = f"/workspaces/{ws}/agents/fake"
    first = client.put(url)
    assert first.status_code == 200 and first.json()["enabled"] is True
    client.patch(url, json={"enabled": False})
    # 다시 설치해도 하나이고, 앞서 정한 것을 바꾸지 않는다
    again = client.put(url, json={"config": {"prefix": "[x]"}}).json()
    assert (again["enabled"], again["config"]["prefix"]) == (False, "[연습]")
    assert session.scalar(select(func.count()).select_from(AgentInstallation)) == 1

    other = make_client(user="user-2")
    check(other.put(url), 403, "FORBIDDEN")
    check(client.put(f"/workspaces/{uuid4()}/agents/fake"), 404, "NOT_FOUND")


@pytest.mark.parametrize(
    "body",
    [{}, {"name": "  "}, {"name": "가" * 51}, {"name": "a", "owner_user_id": "user-2"}],
)
def test_bad_globe_is_not_made(session, client, body):
    check(client.post("/workspaces", json=body), 422, "INVALID_INPUT")
    assert session.scalar(select(func.count()).select_from(Workspace)) == 0


@pytest.mark.parametrize(
    ("name", "body"),
    [("nobody", {}), ("fake", {"config": {"nope": 1}}), ("fake", {"enabled": True})],
)
def test_bad_install_is_not_made(session, client, name, body):
    ws = client.post("/workspaces", json={"name": "a"}).json()["id"]

    response = client.put(f"/workspaces/{ws}/agents/{name}", json=body)
    check(response, 422, "INVALID_INPUT")
    assert session.scalar(select(func.count()).select_from(AgentInstallation)) == 0


def test_missing_required_setting_is_never_left_on(session, client, agent):
    class Needs(AgentConfig):
        channel: str

    agent.config_model = Needs
    ws = client.post("/workspaces", json={"name": "a"}).json()["id"]
    url = f"/workspaces/{ws}/agents/fake"

    check(client.put(url), 422, "INVALID_INPUT")
    assert client.get(f"/workspaces/{ws}/agents").json() == []

    assert client.put(url, json={"config": {"channel": "x"}}).json()["enabled"]
    # 설정 칸이 뒤에 생긴 경우: 꺼 둔 것은 설정 없이 다시 켤 수 없다
    session.execute(update(AgentInstallation).values(enabled=False, config={}))
    check(client.patch(url, json={"enabled": True}), 422, "INVALID_INPUT")
    assert client.get(f"/workspaces/{ws}/agents").json()[0]["enabled"] is False


def test_questions_are_answered_through_trigger(client, agent, ws):
    steps = [
        Question("7:people", "몇 명?", options={"1명": "1명", "2명": "2명"}),
        Question("7:memo", "메모?"),
    ]

    def accept(ctx, payload):
        if not steps or payload.get("question") != steps[0].id:
            raise InvalidInput("지금 묻는 질문이 아니에요")
        steps.pop(0)
        return "7"

    agent.questions = lambda ctx: steps[:1]
    agent.overview = lambda ctx: []
    agent.accept = accept
    agent.run_on_accept = False
    url = f"/workspaces/{ws}/agents/fake"

    assert client.get(f"{url}/questions").json() == [
        {
            "id": "7:people",
            "title": "몇 명?",
            "lines": [],
            "options": {"1명": "1명", "2명": "2명"},
            "fields": {},
            "picks": [],
        }
    ]
    answer = {"question": "7:people", "answer": "2명"}
    assert client.post(f"{url}/trigger", json=answer).status_code == 202
    check(client.post(f"{url}/trigger", json=answer), 422, "INVALID_INPUT")
    assert client.get(f"{url}/questions").json() == [
        {
            "id": "7:memo",
            "title": "메모?",
            "lines": [],
            "options": {},
            "fields": {},
            "picks": [],
        }
    ]


def test_agent_without_questions_has_none(client, ws):
    assert client.get(f"/workspaces/{ws}/agents/fake/questions").json() == []


def test_who_can_read_questions(make_client, client, agent, ws):
    agent.questions = lambda ctx: [Question("1:a", "비밀 질문")]
    agent.overview = lambda ctx: []
    url = f"/workspaces/{ws}/agents/fake/questions"

    check(make_client(user="user-2").get(url), 403, "FORBIDDEN")
    check(make_client(token="x" * 32).get(url), 401, "UNAUTHORIZED")
    check(client.get(f"/workspaces/{ws}/agents/dog/questions"), 404, "NOT_FOUND")
    client.patch(f"/workspaces/{ws}/agents/fake", json={"enabled": False})
    assert client.get(url).json() == []


@pytest.mark.parametrize("error", [RuntimeError, InvalidInput])
def test_question_errors_do_not_leak(client, agent, ws, caplog, error):
    def broken(ctx):
        raise error("비밀 질문")

    agent.questions = broken
    agent.overview = lambda ctx: []

    response = client.get(f"/workspaces/{ws}/agents/fake/questions")
    check(response, 500, "INTERNAL")
    assert "비밀" not in response.text + caplog.text
    assert error.__name__ in caplog.text


def test_run_list_has_card_text_and_pages(client, ws, run_id):
    url = f"/workspaces/{ws}/runs"
    [run] = client.get(url).json()
    assert (run["title"], run["error"]) == ("연습 승인", None)
    assert run["summary"]
    assert client.get(f"{url}?offset=1").json() == []
    assert client.get(f"{url}?offset=-1").status_code == 422


def test_keeps_come_from_work_not_snacks(session, client, ws):
    installation = session.scalar(select(AgentInstallation.id))
    store.add_affinity(session, installation, SNACK, "snack", 1)
    assert client.get(f"/workspaces/{ws}/keeps").json() == []
    for n in range(6):
        store.add_affinity(session, installation, "done", f"done:{n}", 1)
    found = client.get(f"/workspaces/{ws}/keeps").json()
    assert [(k["agent"], k["need"]) for k in found] == [("fake", 1), ("fake", 5)]
    assert all(k["at"] for k in found)
