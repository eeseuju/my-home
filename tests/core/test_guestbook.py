"""방명록: 켠 글로브에만 남기고, 읽고 지우는 것은 주인뿐이다."""

from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from globee.core import api
from globee.core.auth import fixed_token
from globee.core.models import AgentInstallation, Audit, Run, Workspace
from globee.core.runner import Runner

TOKEN = "t" * 32
SECRET = "비밀 방명록 글"


@pytest.fixture
def client(session):
    runner = Runner([], db=lambda: nullcontext(session))

    def _client(user):
        return TestClient(
            api.create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {TOKEN}"},
            raise_server_exceptions=False,
        )

    return _client


def add_globe(session, owner="owner"):
    globe = Workspace(owner_user_id=owner, name="우리 집")
    session.add(globe)
    session.flush()
    session.add_all(
        [
            AgentInstallation(
                workspace_id=globe.id, agent="dog", config={"note": "설정 속 글"}
            ),
            AgentInstallation(workspace_id=globe.id, agent="fridge", enabled=False),
        ]
    )
    session.flush()
    return str(globe.id)


def open_up(client, ws, on=True):
    response = client("owner").put(f"/workspaces/{ws}/visiting", json={"visitable": on})
    assert response.status_code == 200


def sign(client, ws, user="guest", text=SECRET):
    return client(user).post(f"/visit/{ws}/guestbook", json={"text": text})


def test_closed_by_default(session, client):
    ws = add_globe(session)
    owner = client("owner")
    assert owner.get(f"/workspaces/{ws}/visiting").json() == {"visitable": False}
    for response in (
        client("guest").get(f"/visit/{ws}"),
        sign(client, ws),
        client("guest").get(f"/visit/{uuid4()}"),
    ):
        assert response.status_code == 404
    open_up(client, ws)
    open_up(client, ws)  # 두 번 켜도 된다
    assert sign(client, ws).status_code == 201
    open_up(client, ws, on=False)
    assert sign(client, ws).status_code == 404
    assert len(owner.get(f"/workspaces/{ws}/guestbook").json()) == 1  # 주인은 읽는다


def test_visitor_sees_only_the_outside(session, client, caplog):
    ws = add_globe(session)
    open_up(client, ws)
    entry = sign(client, ws).json()["id"]
    guest = client("guest")

    seen = guest.get(f"/visit/{ws}")
    assert seen.json() == {"name": "우리 집", "fairies": ["dog"]}
    for response in (
        guest.get(f"/workspaces/{ws}/guestbook"),
        guest.delete(f"/workspaces/{ws}/guestbook/{entry}"),
        guest.get(f"/workspaces/{ws}/visiting"),
        guest.put(f"/workspaces/{ws}/visiting", json={"visitable": False}),
        guest.get(f"/workspaces/{ws}/agents"),
        guest.get(f"/workspaces/{ws}/records"),
        guest.get(f"/workspaces/{ws}/memos"),
    ):
        assert response.status_code == 403
        assert SECRET not in response.text
    assert guest.get("/workspaces").json() == []

    [one] = client("owner").get(f"/workspaces/{ws}/guestbook").json()
    assert (one["id"], one["author"], one["text"]) == (entry, "guest", SECRET)
    # 글은 로그, 감사로그, 실행(에이전트 입력)에 없다
    assert SECRET not in caplog.text
    assert session.query(Audit).count() == 0 and session.query(Run).count() == 0


def test_owner_deletes_only_own_globe(session, client):
    ws, other = add_globe(session), add_globe(session)
    open_up(client, ws)
    entry = sign(client, ws).json()["id"]
    owner = client("owner")
    assert owner.delete(f"/workspaces/{other}/guestbook/{entry}").status_code == 404
    assert owner.delete(f"/workspaces/{ws}/guestbook/{entry}").status_code == 204
    assert owner.get(f"/workspaces/{ws}/guestbook").json() == []


def test_limits(session, client, monkeypatch):
    monkeypatch.setattr(api, "MAX_PER_GUEST", 2)
    monkeypatch.setattr(api, "MAX_GUEST_ENTRIES", 3)
    ws = add_globe(session)
    open_up(client, ws)
    assert sign(client, ws, "owner").status_code == 403
    for text in ("", "   ", "가" * 201):
        assert sign(client, ws, text=text).status_code == 422
    assert sign(client, ws, text="가" * 200).status_code == 201
    assert sign(client, ws).status_code == 201
    assert sign(client, ws).status_code == 409  # 한 사람
    assert sign(client, ws, "guest-2").status_code == 201
    full = sign(client, ws, "guest-3")  # 글로브 전체
    assert (full.status_code, full.json()["code"]) == (409, "GUESTBOOK_FULL")
    # 시험은 세션을 함께 써서 DB가 거절한 뒤로는 못 쓴다. 그래서 마지막에 본다
    empty = add_globe(session)
    open_up(client, empty)
    assert sign(client, empty, text="널\x00글").status_code == 422
