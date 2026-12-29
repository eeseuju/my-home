"""관리자 API: 관리자만 보고, 개수와 상태만 나간다."""

from contextlib import nullcontext
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import (
    AgentInstallation,
    Run,
    SettingChange,
    Workspace,
)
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
    installed = globes.json()[0]["first_installed_at"]
    assert installed
    assert globes.json() == [
        {
            "id": globe,
            "owner": "user-1",
            "first_installed_at": installed,
            "agents": [{"name": "dog", "enabled": False}],
        },
        {"id": empty, "owner": "user-2", "first_installed_at": None, "agents": []},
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
        assert set(row) == {"run_id", "workspace_id", "agent", "at", "status", "error"}
        assert row["workspace_id"] == globe
        assert row["error"] == "RejectedError"
    for response in (globes, counts, failed):
        assert SECRET not in response.text


def test_settings_history_has_no_values(session, client):
    session.add(SettingChange(name="llm_model", value=SECRET, changed_by="boss"))
    session.flush()
    assert client("user-1").get("/admin/settings/history").status_code == 403
    found = client("boss").get("/admin/settings/history")
    [row] = found.json()
    assert set(row) == {"name", "changed_by", "changed_at"}
    assert SECRET not in found.text
