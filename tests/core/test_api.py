from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from globee.agents.fake import FakeAgent
from globee.core.api import create_app
from globee.core.models import AgentInstallation, Approval
from globee.core.runner import Runner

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
            create_app(runner, token=TOKEN, user=user),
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
        create_app(Runner([]), token="your-test-token", user="user-1")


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
