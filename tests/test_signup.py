"""첫 로그인 때 만드는 글로브. 새 계정에는 주인의 것이 열리지 않는다."""

from contextlib import nullcontext
from datetime import datetime
from threading import Thread

import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from globee.adapters import google_calendar, google_sheets
from globee.adapters.discord import open_discord
from globee.adapters.google_calendar import open_calendar
from globee.adapters.google_sheets import open_sheet
from globee.adapters.local_calendar import LocalCalendar
from globee.adapters.todoist import open_todoist
from globee.agents.calendar import CalendarAgent
from globee.agents.dog import DogAgent
from globee.agents.forge import ForgeAgent
from globee.agents.fridge import FridgeAgent
from globee.agents.organizer import OrganizerAgent
from globee.core import store
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.connections import ConnectionMissing, in_globe, owners
from globee.core.models import Outbox, Run
from globee.core.outbox import SEOUL
from globee.core.runner import Runner
from globee.install import FIRST_GLOBE, starter_agents
from tests.adapters.test_discord import engine  # noqa: F401  진짜로 저장하는 DB

TOKEN = "t" * 32
EVENING = datetime(2027, 1, 1, 19, 0, tzinfo=SEOUL)
OWNER_ENV = {
    "GOOGLE_SERVICE_ACCOUNT_FILE": "key.json",
    "GOOGLE_CALENDAR_ID": "owner-calendar",
    "GOOGLE_SHEET_ID": "owner-sheet",
    "TODOIST_TOKEN": "owner-todoist",
    "DISCORD_WEBHOOK_FRIDGE": "https://discord.com/api/webhooks/1/owner",
    "FORGE_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "FORGE_HMAC_KEY": "h" * 32,
}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name, value in OWNER_ENV.items():
        monkeypatch.setenv(name, value)
    for name in ("LOCAL_OWNER_ID", "GLOBE_OWNER_IDS", "DISCORD_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for module in (google_calendar, google_sheets):
        monkeypatch.setattr(
            module.Credentials, "from_service_account_file", lambda *a, **k: None
        )
        monkeypatch.setattr(module, "AuthorizedSession", lambda credentials: None)


@pytest.fixture
def db(session):
    return lambda: nullcontext(session)


def client(runner, user="newcomer", **more):
    return TestClient(
        create_app(runner, fixed_token(TOKEN, user), **more),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )


def no_llm():
    raise AssertionError("AI를 불렀다")


def real_runner(db):
    """진짜 에이전트와 진짜 여는 함수. AI만 부르면 실패한다."""
    return Runner(
        [
            CalendarAgent(db=db, llm=no_llm),
            OrganizerAgent(db=db, llm=no_llm, now=lambda: EVENING),
            FridgeAgent(db=db, llm=no_llm, now=lambda: EVENING),
            DogAgent(db=db, llm=no_llm),
            ForgeAgent(db=db, llm=no_llm),
        ],
        db=db,
    )


def signed_up(session, db, **more):
    runner = real_runner(db)
    web = client(runner, starter=starter_agents(), auto_create=True, **more)
    [globe] = web.get("/workspaces").json()
    return runner, web, globe["id"]


def test_off_by_default(session, db):
    assert client(real_runner(db)).get("/workspaces").json() == []


def test_first_login_makes_one_globe_with_only_the_calendar(session, db):
    _, web, ws = signed_up(session, db, first=FIRST_GLOBE)
    assert [g["id"] for g in web.get("/workspaces").json()] == [ws]  # 다시 와도 하나
    agents = web.get(f"/workspaces/{ws}/agents").json()
    assert [(a["name"], a["enabled"]) for a in agents] == [("calendar", True)]
    assert web.put(f"/workspaces/{ws}/agents/fridge").status_code == 200  # 직접 부른다
    off = web.patch(f"/workspaces/{ws}/agents/fridge", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False


def test_concurrent_first_logins_make_one_globe(engine):  # noqa: F811
    with Session(engine) as first, Session(engine) as second:
        store.create_first_globe(first, "newcomer", ("fake",))  # 아직 저장 전

        def late():
            store.create_first_globe(second, "newcomer", ("fake",))
            second.commit()

        thread = Thread(target=late)
        thread.start()
        thread.join(1)
        assert thread.is_alive()  # 먼저 온 요청이 끝나기를 기다린다
        first.commit()
        thread.join(10)
        assert not thread.is_alive()
        assert len(store.list_globes(second, "newcomer")) == 1


def test_newcomer_cannot_open_owner_tools(session, db):
    _, _, ws = signed_up(session, db)
    with in_globe(db, ws):
        for opener in [open_sheet, open_todoist]:
            with pytest.raises(ConnectionMissing):
                opener()
        # 캘린더는 앱 달력이 열린다. 주인의 캘린더가 아니다
        assert isinstance(open_calendar(), LocalCalendar)
        # Discord는 글 올리기를 건너뛰는 빈 것을 받는다. 주인의 웹훅은 들어 있지 않다
        discord = open_discord("fridge")
        assert not hasattr(discord, "url") and not hasattr(discord, "session")
        with pytest.raises(ConnectionMissing):
            discord.notify("x")


def test_scheduled_runs_spend_no_ai_and_reach_nothing(session, db, monkeypatch):
    sent = []

    def request(self, method, url, **kwargs):
        sent.append(url)
        raise AssertionError("밖으로 나갔다")

    monkeypatch.setattr(requests.Session, "request", request)
    runner, _, _ = signed_up(session, db)
    runner.send = lambda agent, text: open_discord(agent).notify(text)
    for name in runner.agents:
        runner.run_scheduled(name)
    for _ in range(3):
        runner.send_notifications(EVENING.replace(hour=12))
        session.flush()

    assert sent == []
    runs = [(row.status, row.errors) for row in session.query(Run)]
    notices = [row.status for row in session.query(Outbox)]
    # 저녁 카드 하나, 앱 달력이 비어 있어 주말을 묻는 카드 둘
    assert runs == [("WAITING_APPROVAL", [])] * 3
    assert notices == []  # 주인의 웹훅으로 가지 않는다. 받을 곳이 없어 조용히 버린다


def test_owner_id_is_a_setting(monkeypatch):
    assert owners() == {"demo-user"}
    monkeypatch.setenv("LOCAL_OWNER_ID", "me")
    assert owners() == {"me"}
