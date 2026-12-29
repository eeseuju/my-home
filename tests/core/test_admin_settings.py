"""관리자 설정: 관리자만 바꾸고, 바꾼 값이 바로 쓰인다."""

from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from globee.adapters.llm import OpenAILLM
from globee.core import connections, quota, settings, words
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import InvalidInput
from globee.core.models import (
    AgentInstallation,
    LlmUsage,
    SettingChange,
    Workspace,
)
from globee.core.quota import QuotaExceeded
from globee.core.runner import Runner
from globee.core.states import RunStatus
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


AFFINITY = {
    "affinity_points": 3,
    "affinity_first_day": 4,
    "affinity_first_loss": 1,
    "affinity_second_day": 9,
    "affinity_second_loss": 2,
}


def test_affinity_defaults_yield_to_installation(client, session, install, db):
    assert change(client, affinity=AFFINITY).status_code == 200
    runner = Runner([FakeAgent()], db=db)
    row = session.get(AgentInstallation, install())
    assert runner.affinity_rule(row).affinity_points == 3
    row.config = {"affinity_points": 7}
    rule = runner.affinity_rule(row)
    assert (rule.affinity_points, rule.affinity_first_day) == (7, 4)
    row.config = {"affinity_first_day": 20, "affinity_second_day": 30}
    rule = runner.affinity_rule(row)
    assert (rule.affinity_first_day, rule.affinity_points) == (20, 3)


@pytest.mark.parametrize(
    "body",
    [
        {"affinity": {**AFFINITY, "affinity_points": 0}},
        {"affinity": {**AFFINITY, "affinity_second_day": 4}},
        {"affinity": {"affinity_points": 3}},
        {"words": {"NOPE": "x"}},
        {"words": {"ACCEPTED": " "}},
        {"words": {"ACCEPTED": "{token}"}},
        {"words": {"MARKET_AGAIN": "다시 해 주세요"}},
        {"llm_model": "no spaces"},
    ],
)
def test_bad_new_values_are_refused(client, session, body):
    assert change(client, **body).status_code == 422
    assert session.query(SettingChange).count() == 0


def test_words_change_and_reset(client, session):
    try:
        change(client, words={"ACCEPTED": "받았어요", "RESULT.FAILED": "못 했어요"})
        change(client, words={"BOT_OFF": "(꺼짐)"})
        words.load(session)
        assert words.ACCEPTED == "받았어요"
        assert words.RESULT[RunStatus.FAILED] == "못 했어요"
        assert words.BOT_OFF == " (꺼짐)"  # 앞 공백은 지킨다
        change(client, words={"ACCEPTED": None})
        words.load(session)
        assert words.ACCEPTED == words.DEFAULTS["ACCEPTED"]
        assert words.BOT_OFF == " (꺼짐)"
    finally:
        words.apply({})


def test_model_name_is_used(client, session, db, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "env-model")
    shown = client("boss").get("/admin/settings").json()["llm_model"]
    assert shown["value"] == "env-model"
    changed = change(client, llm_model="gpt-next").json()["llm_model"]
    assert changed["value"] == "gpt-next"
    sent = []

    class Http:
        def post(self, *args, **kwargs):
            sent.append(kwargs["json"]["model"])
            raise InvalidInput("그만")

    llm = OpenAILLM(Http(), "key", "env-model")
    with (
        connections.in_globe(db, globe_of(session, "demo-user")),
        pytest.raises(InvalidInput),
    ):
        llm.extract("지시", "글", Probe)
    assert sent == ["gpt-next"]
    assert change(client, llm_model="").json()["llm_model"]["value"] == "env-model"


def test_first_agents_are_the_default_but_all_can_be_chosen(client):
    boss = client("boss", first=("other",))
    shown = boss.get("/admin/settings").json()["starter_agents"]
    assert (shown["value"], shown["default"], shown["choices"]) == (
        ["other"],
        ["other"],
        list(STARTER),
    )
