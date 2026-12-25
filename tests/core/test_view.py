"""에이전트가 열어 주는 읽기 전용 화면."""

import logging
from contextlib import nullcontext
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from globee.agents.fake import FakeAgent
from globee.core import log
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import InvalidInput
from globee.core.models import Run
from globee.core.runner import Runner

TOKEN = "t" * 32


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def make_client(session, agent):
    def _make(user="user-1", token=TOKEN):
        runner = Runner([agent], db=lambda: nullcontext(session))
        return TestClient(
            create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {token}"},
        )

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def url(client):
    ws = client.post("/workspaces", json={"name": "a"}).json()["id"]
    client.put(f"/workspaces/{ws}/agents/fake")
    return f"/workspaces/{ws}/agents/fake"


def test_view_gets_the_query_and_makes_no_run(session, client, agent, url):
    agent.view = lambda ctx, query: {"asked": query, "줄": ["값", None, 1.5]}

    response = client.get(f"{url}/view?dong=OO동&n=1")
    assert response.json() == {
        "asked": {"dong": "OO동", "n": "1"},
        "줄": ["값", None, 1.5],
    }
    client.patch(url, json={"enabled": False})  # 꺼도 볼 수 있다
    assert client.get(f"{url}/view").json()["asked"] == {}
    assert session.scalar(select(func.count()).select_from(Run)) == 0
    assert agent.external == {}


def test_who_can_view(make_client, client, agent, url):
    assert client.get(f"{url}/view").status_code == 404  # 함수가 없다
    agent.view = lambda ctx, query: {}

    assert make_client(user="user-2").get(f"{url}/view").status_code == 403
    assert make_client(token="x" * 32).get(f"{url}/view").status_code == 401
    missing = f"/workspaces/{uuid4()}/agents/fake/view"
    assert client.get(missing).status_code == 404


def test_invalid_input_keeps_its_message(client, agent, url):
    def view(ctx, query):
        raise InvalidInput("동 이름을 넣어 주세요")

    agent.view = view

    response = client.get(f"{url}/view")
    assert response.status_code == 422
    assert response.json()["message"] == "동 이름을 넣어 주세요"


@pytest.mark.parametrize(
    "answer",
    [
        RuntimeError("비밀 내용"),
        {"at": datetime(2026, 12, 24), "x": "비밀 내용"},
        {"x": float("nan")},
        {"x": {"비밀 내용"}},
        {"x": "비밀 내용\ud800"},
        ["비밀 내용"],
        None,
    ],
)
def test_broken_view_does_not_leak(client, agent, url, caplog, answer):
    def view(ctx, query):
        if isinstance(answer, Exception):
            raise answer
        return answer

    agent.view = view

    response = client.get(f"{url}/view?q=비밀검색")
    assert response.status_code == 503
    assert response.json()["message"] == "지금은 볼 수 없어요"
    ours = [r for r in caplog.records if r.name.startswith("globee")]
    said = response.text + "".join(r.getMessage() for r in ours)
    assert "비밀" not in said and ours


def test_access_log_drops_the_query():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", "/workspaces/a/agents/dog/view?dong=비밀", "1.1", 200),
        None,
    )

    assert log._hide_query(record)
    assert "비밀" not in record.getMessage() and "/view HTTP" in record.getMessage()
