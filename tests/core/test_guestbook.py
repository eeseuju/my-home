"""방명록: 켠 글로브에만 남기고, 읽고 지우는 것은 주인뿐이다."""

from contextlib import nullcontext
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from globee.core import api, store
from globee.core.auth import fixed_token
from globee.core.models import AgentInstallation, Audit, Run, Visit, Workspace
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
    """방문을 켜거나 끄고, 초대 코드를 돌려준다."""
    owner = client("owner")
    response = owner.put(f"/workspaces/{ws}/visiting", json={"visitable": on})
    assert response.status_code == 200
    code = owner.get(f"/workspaces/{ws}/invite").json()["code"]
    return code or owner.post(f"/workspaces/{ws}/invite").json()["code"]


def sign(client, code, user="guest", text=SECRET):
    return client(user).post(f"/visit/{code}/guestbook", json={"text": text})


def test_closed_by_default(session, client):
    ws = add_globe(session)
    owner = client("owner")
    assert owner.get(f"/workspaces/{ws}/visiting").json() == {
        "visitable": False,
        "total": 0,
        "today": 0,
    }
    code = owner.post(f"/workspaces/{ws}/invite").json()["code"]
    for response in (  # 닫힌 글로브는 코드가 맞아도 없는 코드와 같다
        client("guest").get(f"/visit/{code}"),
        sign(client, code),
        client("guest").get("/visit/AAAAAAAA"),
    ):
        assert response.status_code == 404
        assert response.json()["message"] == "방문할 수 없는 글로브예요"
    open_up(client, ws)
    open_up(client, ws)  # 두 번 켜도 된다
    assert client("guest").get(f"/visit/{ws}").status_code == 404  # 번호로는 못 온다
    assert sign(client, ws).status_code == 404
    assert sign(client, code.lower()).status_code == 201
    open_up(client, ws, on=False)
    assert sign(client, code).status_code == 404
    assert len(owner.get(f"/workspaces/{ws}/guestbook").json()) == 1  # 주인은 읽는다


def test_invite_reset(session, client):
    ws = add_globe(session)
    old = open_up(client, ws)
    assert len(old) == 8 and set(old) <= set(store.INVITE_LETTERS)
    guest = client("guest")
    assert guest.get(f"/workspaces/{ws}/invite").status_code == 403
    assert guest.post(f"/workspaces/{ws}/invite").status_code == 403
    new = client("owner").post(f"/workspaces/{ws}/invite").json()["code"]
    assert new != old
    assert guest.get(f"/visit/{old}").status_code == 404
    assert sign(client, old).status_code == 404
    assert guest.get(f"/visit/{new}").status_code == 200


def test_visitor_sees_only_the_outside(session, client, caplog):
    ws = add_globe(session)
    code = open_up(client, ws)
    entry = sign(client, code).json()["id"]
    guest = client("guest")

    seen = guest.get(f"/visit/{code}")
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


def test_visit_counts(session, client):
    ws, other = add_globe(session), add_globe(session)
    code = open_up(client, ws)
    for user in ("guest", "guest", "guest-2", "owner"):  # 주인과 두 번째는 안 센다
        assert client(user).get(f"/visit/{code}").status_code == 200
    owner = client("owner")
    seen = owner.get(f"/workspaces/{ws}/visiting").json()
    assert seen == {"visitable": True, "total": 2, "today": 2}
    session.execute(update(Visit).values(day=date(2000, 1, 1)))
    assert client("guest").get(f"/visit/{code}").status_code == 200  # 다른 날은 센다
    seen = owner.get(f"/workspaces/{ws}/visiting").json()
    assert (seen["total"], seen["today"]) == (3, 1)
    assert owner.get(f"/workspaces/{other}/visiting").json()["total"] == 0
    # 90일 지난 줄은 정리 작업이 지운다. 총 수는 남는다
    Runner([], db=lambda: nullcontext(session)).purge_checkpoints()
    assert [v.day.year for v in session.query(Visit)] != []
    assert 2000 not in [v.day.year for v in session.query(Visit)]
    assert owner.get(f"/workspaces/{ws}/visiting").json()["total"] == 3


def test_owner_deletes_only_own_globe(session, client):
    ws, other = add_globe(session), add_globe(session)
    entry = sign(client, open_up(client, ws)).json()["id"]
    owner = client("owner")
    assert owner.delete(f"/workspaces/{other}/guestbook/{entry}").status_code == 404
    assert owner.delete(f"/workspaces/{ws}/guestbook/{entry}").status_code == 204
    assert owner.get(f"/workspaces/{ws}/guestbook").json() == []


def test_limits(session, client, monkeypatch):
    monkeypatch.setattr(api, "MAX_PER_GUEST", 2)
    monkeypatch.setattr(api, "MAX_GUEST_ENTRIES", 3)
    ws = add_globe(session)
    code = open_up(client, ws)
    assert sign(client, code, "owner").status_code == 403
    for text in ("", "   ", "가" * 201):
        assert sign(client, code, text=text).status_code == 422
    assert sign(client, code, text="가" * 200).status_code == 201
    assert sign(client, code).status_code == 201
    assert sign(client, code).status_code == 409  # 한 사람
    assert sign(client, code, "guest-2").status_code == 201
    full = sign(client, code, "guest-3")  # 글로브 전체
    assert (full.status_code, full.json()["code"]) == (409, "GUESTBOOK_FULL")
    # 시험은 세션을 함께 써서 DB가 거절한 뒤로는 못 쓴다. 그래서 마지막에 본다
    empty = add_globe(session)
    code = open_up(client, empty)
    assert sign(client, code, text="널\x00글").status_code == 422
