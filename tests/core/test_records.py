"""기록 카드 API. 여러 에이전트의 지난 결과를 모아 보여 준다."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.contract import AgentConfig, Record
from globee.core.runner import Runner
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def card(id, hours=0, **changes):
    values = {"title": "제목", "summary": "요약", "status": "끝", **changes}
    values.setdefault("at", NOW + timedelta(hours=hours))
    return Record(id=id, **values)


class Other(FakeAgent):
    name = "other"


class Silent(FakeAgent):
    name = "silent"  # records가 없다


@pytest.fixture
def fake():
    return FakeAgent()


@pytest.fixture
def other():
    return Other()


@pytest.fixture
def make_client(session, fake, other):
    def _make(user="user-1", token=TOKEN):
        runner = Runner([fake, other, Silent()], db=lambda: nullcontext(session))
        return TestClient(
            create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {token}"},
        )

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def ws(client):
    ws = client.post("/workspaces", json={"name": "a"}).json()["id"]
    for name in ("fake", "other", "silent"):
        assert client.put(f"/workspaces/{ws}/agents/{name}").status_code == 200
    return ws


def read(client, ws, query=""):
    response = client.get(f"/workspaces/{ws}/records{query}")
    assert response.status_code == 200
    body = response.json()
    return [(r["agent"], r["id"]) for r in body["records"]], body["failed"]


def test_cards_are_mixed_newest_first(client, fake, other, ws):
    fake.records = lambda ctx: [card("a", 3), card("b", 1)]
    other.records = lambda ctx: [card("c", 2, items=["줄"], link="https://a.kr/1")]

    assert read(client, ws) == ([("fake", "a"), ("other", "c"), ("fake", "b")], [])
    assert read(client, ws, "?agent=other") == ([("other", "c")], [])
    assert read(client, ws, "?agent=silent") == ([], [])
    [only] = client.get(f"/workspaces/{ws}/records?agent=other").json()["records"]
    assert only == {
        "agent": "other",
        "id": "c",
        "title": "제목",
        "summary": "요약",
        "status": "끝",
        "at": "2026-12-24T14:00:00Z",
        "items": ["줄"],
        "link": "https://a.kr/1",
        "recheck": None,
    }


def test_disabled_agent_still_shows_records(client, fake, ws):
    fake.records = lambda ctx: [card("a")]
    client.patch(f"/workspaces/{ws}/agents/fake", json={"enabled": False})

    assert read(client, ws) == ([("fake", "a")], [])


def test_only_the_newest_fifty_per_agent(client, fake, other, ws):
    fake.records = lambda ctx: (card(str(n), -n) for n in range(60))
    other.records = lambda ctx: [card("x", -100)]

    found, _ = read(client, ws)
    assert len(found) == 51 and found[49] == ("fake", "49")


@pytest.mark.parametrize(
    "bad",
    [
        {"link": "javascript:alert(1)"},
        {"link": " https://a.kr"},
        {"link": "data:text/html,x"},
        {"link": "//a.kr"},
        {"at": datetime(2026, 12, 24)},  # 시간대가 없으면 순서를 정할 수 없다
        {"title": None},
        {"title": "비밀\ud800"},
        {"items": [1]},
    ],
)
def test_bad_card_fails_only_its_agent(client, fake, other, ws, caplog, bad):
    fake.records = lambda ctx: [card("ok"), card("bad", **{"title": "비밀", **bad})]
    other.records = lambda ctx: [card("c")]

    assert read(client, ws) == ([("other", "c")], ["fake"])
    assert "비밀" not in caplog.text


def test_broken_agent_does_not_hide_the_rest(client, fake, other, ws, caplog):
    def broken(ctx):
        raise RuntimeError("비밀 카드")

    fake.records = broken
    other.records = lambda ctx: [card("c")]

    response = client.get(f"/workspaces/{ws}/records")
    assert response.json()["failed"] == ["fake"]
    assert [r["id"] for r in response.json()["records"]] == ["c"]
    assert "비밀" not in response.text + caplog.text
    assert "RuntimeError" in caplog.text


def test_bad_settings_fail_only_their_agent(client, fake, other, ws):
    class Needs(AgentConfig):
        channel: str

    fake.config_model = Needs
    fake.records = lambda ctx: [card("a")]
    other.records = lambda ctx: [card("c")]

    assert read(client, ws) == ([("other", "c")], ["fake"])


def test_unregistered_installation_is_skipped(session, client, other, ws):
    other.records = lambda ctx: [card("c")]
    runner = Runner([other], db=lambda: nullcontext(session))

    found, failed = runner.records(ws)
    assert [r["id"] for r in found] == ["c"] and failed == []


def test_who_can_read_records(make_client, client, ws):
    url = f"/workspaces/{ws}/records"

    assert make_client(user="user-2").get(url).status_code == 403
    assert make_client(token="x" * 32).get(url).status_code == 401
    assert client.get(f"{url}?agent=nobody").status_code == 404
    assert client.get(f"/workspaces/{uuid4()}/records").status_code == 404
