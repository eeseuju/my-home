"""현황: 글로브 주인만 보고, 원문은 없고, 한 요정이 실패해도 나머지는 나온다."""

from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.contract import Question, Record
from globee.core.models import AgentInstallation, Run
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32


@pytest.fixture
def agent():
    agent = FakeAgent()
    agent.questions = lambda ctx: [Question("q1", "어디로 갈까요?", ["숨길 줄"])]
    agent.overview = lambda ctx: ["재료 3개"]
    return agent


@pytest.fixture
def globe(session, agent, install):
    runner = Runner([agent], db=lambda: nullcontext(session))
    installation = install()
    workspace = session.get_one(AgentInstallation, installation).workspace_id

    def client(user="user-1"):
        return TestClient(
            create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {TOKEN}"},
            raise_server_exceptions=False,
        )

    return runner, installation, f"/workspaces/{workspace}", client


def add_run(session, installation, status, key, attempt=1):
    row = Run(
        id=uuid4(),
        installation_id=installation,
        business_key=key,
        attempt=attempt,
        status=status,
    )
    session.add(row)
    session.flush()
    return str(row.id)


def test_todo_agents_and_recent(session, globe):
    runner, installation, ws, client = globe
    runner.submit(installation, {"text": "비밀 원문"})
    broken = add_run(session, installation, S.FAILED, "a")
    add_run(session, installation, S.FAILED, "b")  # 다시 해서 성공했다
    add_run(session, installation, S.SUCCEEDED, "b", attempt=2)

    response = client().get(f"{ws}/overview")
    shown = response.json()

    assert len(shown["todo"]["approvals"]) == 1
    assert shown["todo"]["questions"] == [
        {"agent": "fake", "id": "q1", "title": "어디로 갈까요?"}
    ]
    assert [r["run_id"] for r in shown["todo"]["failed"]] == [broken]
    [fake] = shown["agents"]
    assert fake["enabled"] and "score" in fake["affinity"] and "config" not in fake
    assert shown["snacks"] == 0 and shown["unavailable"] == []
    assert len(shown["recent"]) == 4 and shown["recent"][0]["what"] is None
    assert "비밀" not in response.text and "숨길 줄" not in response.text


def test_records_say_what_was_done(session, agent, globe):
    runner, installation, ws, client = globe
    at = "2027-01-05T10:00:00+09:00"
    agent.records = lambda ctx: [Record("1", "OO동 · 전세", "요약", "🟢", at)]

    [one] = client().get(f"{ws}/overview").json()["recent"]

    assert (one["agent"], one["what"], one["result"]) == ("fake", "OO동 · 전세", "🟢")


def test_one_failing_agent_does_not_hide_the_rest(session, agent, globe, caplog):
    runner, installation, ws, client = globe

    def fail(ctx):
        raise OSError("비밀 원문")

    agent.questions = agent.overview = agent.records = fail
    add_run(session, installation, S.FAILED, "a")

    shown = client().get(f"{ws}/overview").json()
    one = client().get(f"{ws}/agents/fake/overview")

    assert shown["unavailable"] == ["fake"] and len(shown["todo"]["failed"]) == 1
    assert (one.status_code, one.json()["code"]) == (503, "VIEW_UNAVAILABLE")
    assert "비밀" not in one.text and "비밀" not in caplog.text


def test_one_agent_shows_the_same_lines_as_discord(globe):
    runner, installation, ws, client = globe
    assert client().get(f"{ws}/agents/fake/overview").json() == {"lines": ["재료 3개"]}


def test_other_people_cannot_see(globe):
    runner, installation, ws, client = globe
    other = client("user-2")
    assert other.get(f"{ws}/overview").status_code == 403
    assert other.get(f"{ws}/agents/fake/overview").status_code == 403
