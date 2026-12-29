"""연결 API와, 연결 없는 글로브의 승인. 외부에는 아무것도 보내지 않는다."""

from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from globee.adapters.discord import open_discord
from globee.agents.calendar import CalendarAgent
from globee.agents.calendar.schema import SEOUL
from globee.agents.forge import ForgeAgent
from globee.core import connections
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.connections import in_globe
from globee.core.contract import SKIPPED, Action, Step
from globee.core.errors import LookupUnavailable, RejectedError
from globee.core.models import Connection, Outbox, Run, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from tests.agents.forge.test_graph import TEXT, FakeLLM, FakeTool
from tests.fake_agent import FakeAgent

TOKEN = "t" * 32
HOOK = "https://discord.com/api/webhooks/123/secret-token_x"


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for name in ("CONNECTION_ENCRYPTION_KEY", "FORGE_ENCRYPTION_KEY"):
        monkeypatch.setenv(name, Fernet.generate_key().decode())
    monkeypatch.setenv("FORGE_HMAC_KEY", "k" * 32)
    monkeypatch.setenv("LOCAL_OWNER_ID", "owner")
    monkeypatch.setenv("GLOBE_OWNER_IDS", "")


@pytest.fixture
def db(session):
    @contextmanager
    def nested():
        with session.begin_nested():
            yield session

    return nested


def _globe(session, owner):
    globe = Workspace(owner_user_id=owner, name=owner)
    session.add(globe)
    session.flush()
    return globe.id


def _client(db, user):
    return TestClient(
        create_app(Runner([], db=db), fixed_token(TOKEN, user)),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )


def test_connect_list_and_disconnect_never_show_the_value(session, db, caplog):
    caplog.set_level("DEBUG")
    ws, client = _globe(session, "user-1"), _client(db, "user-1")
    url = f"/workspaces/{ws}/connections"

    put = client.put(f"{url}/discord", json={"value": HOOK})
    listed = client.get(url)

    assert put.status_code == 204 and listed.json() == {"connected": ["discord"]}
    stored = session.scalars(select(Connection.secret)).one()
    for text in (put.text, listed.text, caplog.text, stored):
        assert "secret-token" not in text
    assert client.delete(f"{url}/discord").status_code == 204
    assert client.get(url).json() == {"connected": []}


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://discord.com/api/webhooks/1/a",
        "https://evil.example/api/webhooks/1/a",
        "https://discord.com.evil.example/api/webhooks/1/a",
        "https://discord.com@evil.example/api/webhooks/1/a",
        "https://discordapp.com/api/webhooks/1/a",
        "https://discord.com/api/webhooks/abc/a",
        "https://discord.com/api/webhooks/1/a/../../x",
        "https://discord.com/api/webhooks/1/a?x=secret-token",
        "https://discord.com/api/webhooks/1/a\n",
        123,
    ],
)
def test_other_addresses_are_refused(session, db, value):
    ws, client = _globe(session, "user-1"), _client(db, "user-1")

    response = client.put(
        f"/workspaces/{ws}/connections/discord", json={"value": value}
    )

    assert response.status_code == 422 and "secret-token" not in response.text
    assert session.scalars(select(Connection)).all() == []


def test_only_discord_and_only_my_globe(session, db):
    theirs, client = _globe(session, "user-2"), _client(db, "user-1")
    mine = _globe(session, "user-1")
    connections.save(session, theirs, "discord", HOOK)
    url = f"/workspaces/{theirs}/connections"

    assert client.get(url).status_code == 403
    assert client.put(f"{url}/discord", json={"value": HOOK}).status_code == 403
    assert client.delete(f"{url}/discord").status_code == 403
    assert connections.linked(session, theirs) == ["discord"]
    todoist = client.put(f"/workspaces/{mine}/connections/todoist", json={"value": "x"})
    assert todoist.status_code == 422


class Calendar(FakeTool):
    def __init__(self):
        super().__init__("calendar.create_event")

    def update_event_action(self):
        return self._action()


def _calendar_run(db):
    start = datetime.now(SEOUL) + timedelta(days=3)
    payload = {
        "kind": "create",
        "source": "organizer",
        "title": "약속",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=1)).isoformat(),
    }
    calendar = Calendar()
    agent = CalendarAgent(calendar=lambda: calendar, db=db)
    return agent, payload, [calendar]


def _forge_run(db):
    todo, calendar = FakeTool("todo.create_task"), FakeTool("calendar.create_event")
    agent = ForgeAgent(
        todoist=lambda: todo,
        calendar=lambda: calendar,
        discord=lambda: open_discord("forge"),
        llm=FakeLLM(),
        db=db,
    )
    return agent, {"text": TEXT}, [todo, calendar]


@pytest.mark.parametrize("make", [_calendar_run, _forge_run])
def test_globe_without_discord_succeeds_by_skipping_the_post(
    session, db, install, make
):
    agent, payload, tools = make(db)
    installation = install(agent=agent.name)  # 주인은 user-1. .env 주인이 아니다
    runner = Runner([agent], db=db)

    runner.submit(installation, payload)
    runner.run_pending(installation)
    run = session.scalars(select(Run)).one()

    assert runner.decide(run.id, approved=True, by="user-1") == S.SUCCEEDED
    session.refresh(run)
    assert SKIPPED in run.external_ids.values()
    assert all(tool.created for tool in tools)


def test_unlinked_discord_does_not_forget_a_real_post(session, db):
    with in_globe(db, _globe(session, "stranger")):
        action = open_discord("calendar").post_message_action()
        with pytest.raises(RejectedError):
            action.undo("wh1:2")
        with pytest.raises(LookupUnavailable):
            action.verify("wh1:2")
        with pytest.raises(connections.NotLinked):
            open_discord("calendar").notify("x")


class PostThenFail(FakeAgent):
    """메모를 만들고, Discord에 올리고(건너뜀), 마지막 단계가 거절된다."""

    def build_graph(self, ctx):
        graph = super().build_graph(ctx)

        def execute(state):
            steps = [
                Step("fake.create_note", {"title": "a"}),
                Step("discord.post_message", {"content": "b"}),
                Step("fake.refused", {}),
            ]
            ctx.execute(steps)
            return {}

        graph.nodes.pop("execute")
        graph.add_node("execute", execute)
        return graph

    def actions(self, ctx):
        def refuse(data, marker):
            raise RejectedError("거절")

        post = open_discord("fake").post_message_action()
        refused = Action("fake.refused", refuse, None, None, lambda marker: None)
        return super().actions(ctx) | {post.name: post, refused.name: refused}


def test_failure_after_a_skipped_post_is_compensated(session, db, install):
    agent = PostThenFail()
    runner = Runner([agent], db=db)
    runner.submit(install(agent="fake"), {"text": "x"})
    run = session.scalars(select(Run)).one()

    assert runner.decide(run.id, approved=True, by="user-1") == S.COMPENSATED
    session.refresh(run)
    assert agent.external == {}  # 앞에서 만든 메모는 지웠다
    assert SKIPPED in run.external_ids.values()


@pytest.mark.parametrize(("linked", "shown"), [(False, False), (True, True)])
def test_card_hides_the_post_that_would_be_skipped(session, db, install, linked, shown):
    agent, payload, _ = _calendar_run(db)
    installation = install(agent=agent.name)
    if linked:
        ws = session.scalars(select(Workspace.id)).one()
        connections.save(session, ws, "discord", HOOK)
    runner = Runner([agent], db=db)
    runner.submit(installation, payload)
    runner.run_pending(installation)

    card = runner.card(session.scalars(select(Run)).one().id)

    assert any("Discord" in line for line in card["planned"]) == shown
    assert any("Calendar" in line for line in card["planned"])


@pytest.mark.parametrize("broken", [False, True])
def test_notice_without_discord_is_dropped_but_a_broken_link_fails(
    session, db, install, broken
):
    installation = install(agent="fake")
    if broken:  # 연결은 있는데 열 수 없다
        ws = session.scalars(select(Workspace.id)).one()
        session.add(Connection(workspace_id=ws, service="discord", secret="x"))
    runner = Runner(
        [FakeAgent()], db=db, send=lambda name, text: open_discord(name).notify(text)
    )
    runner.submit(installation, {"text": "x"})
    [before] = session.scalars(select(Outbox)).all()

    runner.send_notifications(now=datetime(2027, 1, 1, 12, tzinfo=SEOUL))

    left = session.scalars(select(Outbox)).all()
    assert [n.tries for n in left] == ([1] if broken else [])


def test_owner_still_uses_env(session, db, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_CALENDAR", HOOK)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "")
    with in_globe(db, _globe(session, "owner")):
        assert open_discord("calendar").url == HOOK
