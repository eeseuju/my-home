"""메모판과 표별 개수. 글로브 주인만 보고, 그 글로브 것만 센다."""

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import AgentInstallation, Audit, Workspace
from globee.core.runner import Runner
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(session):
    def _make(user="user-1"):
        runner = Runner([FakeAgent()], db=lambda: nullcontext(session))
        app = create_app(runner, fixed_token(TOKEN, user))
        return TestClient(app, headers=HEADERS, raise_server_exceptions=False)

    return _make


def globe(session, owner="user-1"):
    row = Workspace(owner_user_id=owner, name="집")
    session.add(row)
    session.flush()
    return f"/workspaces/{row.id}"


def test_add_list_and_remove(session, client, caplog):
    me, ws = client(), globe(session)
    made = me.post(f"{ws}/memos", json={"text": " 비밀 메모 ", "color": "pink"})
    assert made.status_code == 201
    mine = me.post(f"{ws}/memos", json={"text": "나만", "scope": "mine"}).json()

    [team] = me.get(f"{ws}/memos").json()
    assert team == made.json()
    assert (team["text"], team["color"]) == ("비밀 메모", "pink")
    assert me.get(f"{ws}/memos?scope=mine").json() == [mine]

    assert me.delete(f"{ws}/memos/{team['id']}").status_code == 204
    assert me.delete(f"{ws}/memos/{team['id']}").status_code == 404
    assert me.get(f"{ws}/memos").json() == []
    assert session.query(Audit).count() == 0 and "비밀" not in caplog.text


def test_other_people_cannot_see_or_change(session, client):
    ws, theirs = globe(session), globe(session, "user-2")
    memo = client().post(f"{ws}/memos", json={"text": "내 것"}).json()
    other = client("user-2")

    assert other.get(f"{ws}/memos").status_code == 403
    assert other.post(f"{ws}/memos", json={"text": "남"}).status_code == 403
    assert other.delete(f"{ws}/memos/{memo['id']}").status_code == 403
    assert other.get(f"{ws}/counts").status_code == 403
    # 자기 글로브 주소에 남의 메모 번호를 넣어도 지워지지 않는다
    assert other.delete(f"{theirs}/memos/{memo['id']}").status_code == 404
    assert client().get(f"{ws}/memos").json() == [memo]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"text": "  "},
        {"text": "가" * 201},
        {"text": "글", "color": "red"},
        {"text": "글", "scope": "all"},
        {"text": "글", "by": "user-2"},
    ],
)
def test_wrong_memo_is_refused_without_echo(session, client, body):
    response = client().post(f"{globe(session)}/memos", json=body)
    assert response.status_code == 422
    assert response.json()["message"] == "보낸 값의 형식이 올바르지 않아요"


def test_memo_count_is_limited_per_scope(session, client, monkeypatch):
    monkeypatch.setattr("globee.core.api.MAX_MEMOS", 2)
    me, ws = client(), globe(session)
    codes = [me.post(f"{ws}/memos", json={"text": "글"}).status_code for _ in "123"]
    assert codes == [201, 201, 409]
    assert me.post(f"{ws}/memos", json={"text": "글", "scope": "mine"}).is_success


def test_counts_only_this_globe(session, client, install):
    row = session.get_one(AgentInstallation, install())
    ws = f"/workspaces/{row.workspace_id}"
    me = client()
    empty = {"runs": 0, "approvals": 0, "outbox": 0, "audit": 0}
    assert me.get(f"{globe(session)}/counts").json() == empty

    sent = me.post(f"{ws}/agents/fake/trigger", json={"text": "안녕"})
    assert sent.status_code == 202
    found = me.get(f"{ws}/counts").json()
    assert (found["runs"], found["approvals"], found["outbox"]) == (1, 1, 1)
    assert found["audit"] == session.query(Audit).count() > 0
    assert me.get(f"{globe(session)}/counts").json() == empty
