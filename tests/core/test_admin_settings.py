"""관리자 설정: 관리자만 바꾸고, 바꾼 값이 바로 쓰인다."""

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from globee.adapters.llm import OpenAILLM
from globee.core import connections, quota, settings
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import LlmUsage, SettingChange, Workspace
from globee.core.quota import QuotaExceeded
from globee.core.runner import Runner
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
STARTER = ("fake", "other")


class Probe(BaseModel):
    name: str


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("ADMIN_IDS", "boss")
    for name in ("LOCAL_OWNER_ID", "GLOBE_OWNER_IDS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def db(session):
    return lambda: nullcontext(session)


@pytest.fixture
def client(db):
    runner = Runner([FakeAgent()], db=db)

    def _client(user, **more):
        app = create_app(runner, fixed_token(TOKEN, user), starter=STARTER, **more)
        return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})

    return _client


def change(client, **body):
    return client("boss").patch("/admin/settings", json=body)


def globes(client, user):
    return client(user).get("/workspaces").json()


def test_only_admin_reads_and_changes(client, session):
    user = client("user-1")
    assert user.get("/admin/settings").status_code == 403
    response = user.patch("/admin/settings", json={"auto_create_globe": True})
    assert response.status_code == 403
    assert session.query(SettingChange).count() == 0


@pytest.mark.parametrize("auto_create", [False, True])
def test_default_follows_env_until_changed(client, auto_create):
    shown = client("boss", auto_create=auto_create).get("/admin/settings").json()
    one = shown["auto_create_globe"]
    assert (one["value"], one["default"], one["changed_by"]) == (
        auto_create,
        auto_create,
        None,
    )
    assert shown["daily_llm_limit"]["value"] == 20
    assert shown["starter_agents"]["choices"] == list(STARTER)


def test_toggle_takes_effect_and_keeps_history(client, session):
    assert globes(client, "first") == []
    changed = change(client, auto_create_globe=True).json()["auto_create_globe"]
    assert changed["value"] is True and changed["changed_by"] == "boss"
    assert changed["changed_at"]
    assert len(globes(client, "first")) == 1
    change(client, auto_create_globe=False)
    assert globes(client, "second") == []
    assert [row.value for row in session.query(SettingChange)] == [True, False]


def test_starter_agents_apply_to_new_globes(client):
    change(client, auto_create_globe=True, starter_agents=["other", "other"])
    [globe] = globes(client, "newcomer")
    agents = client("newcomer").get(f"/workspaces/{globe['id']}/agents").json()
    assert [a["name"] for a in agents] == ["other"]


@pytest.mark.parametrize(
    "body",
    [
        {"starter_agents": []},
        {"starter_agents": ["nobody"]},
        {"daily_llm_limit": -1},
        {"daily_llm_limit": 1001},
        {"daily_llm_limit": "5"},
        {"auto_create_globe": "yes"},
        {"LLM_API_KEY": "x"},
    ],
)
def test_bad_values_are_refused(client, session, body):
    assert change(client, **body).status_code == 422
    assert session.query(SettingChange).count() == 0


def globe_of(session, owner):
    row = Workspace(owner_user_id=owner, name="집")
    session.add(row)
    session.flush()
    return row.id


def test_daily_limit_counts_strangers_only(session, db):
    settings.change(session, settings.DAILY_LLM_LIMIT, 2, "boss")
    stranger, owner = globe_of(session, "stranger"), globe_of(session, "demo-user")
    with connections.in_globe(db, stranger):
        quota.charge()
        quota.charge()
        with pytest.raises(QuotaExceeded):
            quota.charge()
    with connections.in_globe(db, owner):
        for _ in range(5):
            quota.charge()
    quota.charge()  # 글로브 밖
    assert [(u.owner_user_id, u.calls) for u in session.query(LlmUsage)] == [
        ("stranger", 2)
    ]


def test_over_the_limit_the_ai_is_not_called(session, db):
    settings.change(session, settings.DAILY_LLM_LIMIT, 0, "boss")
    llm = OpenAILLM(None, "key", "model")  # 부르면 AttributeError
    with (
        connections.in_globe(db, globe_of(session, "stranger")),
        pytest.raises(QuotaExceeded),
    ):
        llm.extract("지시", "글", Probe)
