"""관리자 API: 관리자만 보고, 개수와 상태만 나간다."""

from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import AgentInstallation, Run, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus as S

TOKEN = "t" * 32
SECRET = "비밀 글"
PATHS = ["/admin/workspaces", "/admin/runs/counts", "/admin/runs/failed"]


@pytest.fixture
def client(session, monkeypatch):
    monkeypatch.setenv("ADMIN_IDS", "boss, other-boss")
    runner = Runner([], db=lambda: nullcontext(session))

    def _client(user):
        return TestClient(
            create_app(runner, fixed_token(TOKEN, user)),
            headers={"Authorization": f"Bearer {TOKEN}"},
            raise_server_exceptions=False,
        )

    return _client


def add(session):
    globe = Workspace(owner_user_id="user-1", name=SECRET)
    empty = Workspace(owner_user_id="user-2", name=SECRET)
    session.add_all([globe, empty])
    session.flush()
    installation = AgentInstallation(
        workspace_id=globe.id, agent="dog", config={"note": SECRET}, enabled=False
    )
    session.add(installation)
    session.flush()
    for status in (S.FAILED, S.MANUAL_REQUIRED, S.SUCCEEDED, S.COMPENSATED):
        session.add(
            Run(
                installation_id=installation.id,
                business_key=f"{SECRET} {uuid4()}",
                status=status,
                errors=["TimeoutError", "RejectedError"],
                external_ids={"x": SECRET},
            )
        )
    session.flush()
    return str(globe.id), str(empty.id)


@pytest.mark.parametrize("path", PATHS)
def test_only_admin_can_read(client, monkeypatch, path):
    assert client("user-1").get(path).status_code == 403
    assert client("boss").get(path).status_code == 200
    assert client("boss").get(path, headers={"Authorization": ""}).status_code == 401
    monkeypatch.setenv("ADMIN_IDS", "")  # 비우면 아무도 아니다
    assert client("boss").get(path).status_code == 403


def test_me(client):
    assert client("other-boss").get("/admin/me").json() == {"admin": True}
    assert client("user-1").get("/admin/me").json() == {"admin": False}


def test_shows_counts_and_states_only(session, client):
    globe, empty = add(session)
    boss = client("boss")

    globes = boss.get("/admin/workspaces")
    assert globes.json() == [
        {
            "id": globe,
            "owner": "user-1",
            "agents": [{"name": "dog", "enabled": False}],
        },
        {"id": empty, "owner": "user-2", "agents": []},
    ]
    counts = boss.get("/admin/runs/counts")
    assert counts.json()["SUCCEEDED"] == 1 and counts.json()["REJECTED"] == 0
    assert set(counts.json()) == set(S)
    failed = boss.get("/admin/runs/failed")
    assert sorted(row["status"] for row in failed.json()) == [
        "FAILED",
        "MANUAL_REQUIRED",
    ]
    for row in failed.json():
        assert set(row) == {"agent", "at", "status", "error"}
        assert row["error"] == "RejectedError"
    for response in (globes, counts, failed):
        assert SECRET not in response.text
