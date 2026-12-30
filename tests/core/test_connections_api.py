"""연결 API와, 연결 없는 글로브의 승인. 외부에는 아무것도 보내지 않는다."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from globee.adapters import google_calendar
from globee.adapters import todoist as todoist_adapter
from globee.adapters.discord import open_discord
from globee.adapters.todoist import Todoist, open_todoist
from globee.agents.calendar import CalendarAgent
from globee.agents.calendar.schema import SEOUL
from globee.agents.forge import ForgeAgent
from globee.agents.forge.models import ForgeTodo
from globee.core import connections
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.connections import in_globe
from globee.core.contract import SKIPPED, Action, Step
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError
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

    assert put.status_code == 204 and listed.json() == {
        "connected": ["discord"],
        "from_env": [],
    }
    stored = session.scalars(select(Connection.secret)).one()
    for text in (put.text, listed.text, caplog.text, stored):
        assert "secret-token" not in text
    assert client.delete(f"{url}/discord").status_code == 204
    assert client.get(url).json() == {"connected": [], "from_env": []}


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


def test_env_services_are_named_only_to_the_owner(session, db, monkeypatch):
    for name in list(os.environ):
        if name.startswith(("DISCORD_", "GOOGLE_", "TODOIST_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("LOCAL_OWNER_ID", "owner")
    monkeypatch.setenv("TODOIST_TOKEN", "secret-token")
    monkeypatch.setenv("DISCORD_WEBHOOK_DOG", HOOK)
    monkeypatch.setenv("GOOGLE_CALENDAR_ID", "me@example.com")  # 계정 파일이 없다
    mine, theirs = _globe(session, "owner"), _globe(session, "user-1")

    listed = _client(db, "owner").get(f"/workspaces/{mine}/connections")

    assert listed.json() == {"connected": [], "from_env": ["todoist", "discord"]}
    assert "secret-token" not in listed.text and HOOK not in listed.text
    other = _client(db, "user-1").get(f"/workspaces/{theirs}/connections")
    assert other.json()["from_env"] == []


def test_only_known_services_and_only_my_globe(session, db):
    theirs, client = _globe(session, "user-2"), _client(db, "user-1")
    mine = _globe(session, "user-1")
    connections.save(session, theirs, "discord", HOOK)
    url = f"/workspaces/{theirs}/connections"

    assert client.get(url).status_code == 403
    assert client.put(f"{url}/discord", json={"value": HOOK}).status_code == 403
    assert client.delete(f"{url}/discord").status_code == 403
    assert connections.linked(session, theirs) == ["discord"]
    sheet = client.put(
        f"/workspaces/{mine}/connections/google_sheet", json={"value": "x"}
    )
    assert sheet.status_code == 422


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
    return agent, {"text": TEXT}, [todo]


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
    assert any("앱 달력" in line for line in card["planned"])  # 캘린더 연결 없음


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


SECRET = "0123456789abcdef0123456789abcdef01234567"  # gitleaks:allow (시험용 가짜 값)
CALENDAR = "me@example.com"


class Checks:
    """밖에 묻는 대신 적어 두고, 정해 둔 오류를 낸다."""

    def __init__(self):
        self.seen, self.error = [], None

    def __call__(self, *args):
        self.seen.append(args)
        if self.error:
            raise self.error


def _app(db, user, check):
    app = create_app(
        Runner([], db=db),
        fixed_token(TOKEN, user),
        check_todoist=check,
        check_calendar=check,
        calendar_account=lambda: "robot@example.iam.gserviceaccount.com",
    )
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def test_todoist_and_calendar_are_checked_then_saved_encrypted(session, db, caplog):
    caplog.set_level("DEBUG", logger="globee")
    ws, check = _globe(session, "user-1"), Checks()
    client = _app(db, "user-1", check)
    url = f"/workspaces/{ws}/connections"

    code = client.get(f"{url}/google_calendar/code").json()
    body = {"value": SECRET, "project_id": "p1"}
    assert client.put(f"{url}/todoist", json=body).status_code == 204
    put = client.put(f"{url}/google_calendar", json={"value": CALENDAR})
    assert put.status_code == 204

    assert check.seen == [(SECRET, "p1"), (CALENDAR, code["code"])]
    listed = client.get(url)
    assert listed.json() == {
        "connected": ["google_calendar", "todoist"],
        "from_env": [],
    }
    stored = str(session.scalars(select(Connection.secret)).all())
    for text in (listed.text, caplog.text, stored):
        assert SECRET not in text and CALENDAR not in text
    with in_globe(db, ws):
        todoist = open_todoist()
        assert todoist.project_id == "p1"
        assert todoist.session.headers["Authorization"] == f"Bearer {SECRET}"
        assert connections.lookup("google_calendar") == CALENDAR
    assert client.delete(f"{url}/todoist").status_code == 204
    assert client.get(url).json() == {"connected": ["google_calendar"], "from_env": []}


def test_code_differs_by_globe_and_stranger_gets_none(session, db):
    mine, theirs = _globe(session, "user-1"), _globe(session, "user-2")
    client = _app(db, "user-1", Checks())

    assert connections.proof_code(mine) != connections.proof_code(theirs)
    path = f"/workspaces/{theirs}/connections/google_calendar/code"
    assert client.get(path).status_code == 403


@pytest.mark.parametrize(
    ("service", "body"),
    [
        ("todoist", {"value": "short"}),
        ("todoist", {"value": SECRET + "\r\nX: y"}),
        ("todoist", {"value": SECRET, "project_id": "../x"}),
        ("google_calendar", {"value": "primary"}),
        ("google_calendar", {"value": "a@b.com/../x"}),
        ("google_calendar", {"value": CALENDAR, "project_id": "p"}),
    ],
)
def test_bad_shapes_are_not_even_checked(session, db, service, body):
    ws, check = _globe(session, "user-1"), Checks()

    response = _app(db, "user-1", check).put(
        f"/workspaces/{ws}/connections/{service}", json=body
    )

    assert response.status_code == 422 and check.seen == []


@pytest.mark.parametrize(
    ("error", "status"),
    [(InvalidInput("틀려요"), 422), (LookupUnavailable("x"), 503), (KeyError(), 503)],
)
def test_failed_check_saves_nothing(session, db, error, status):
    ws, check = _globe(session, "user-1"), Checks()
    check.error = error

    response = _app(db, "user-1", check).put(
        f"/workspaces/{ws}/connections/todoist", json={"value": SECRET}
    )

    assert response.status_code == status and SECRET not in response.text
    assert session.scalars(select(Connection)).all() == []


@pytest.mark.parametrize("linked", [False, True])
def test_forge_uses_the_linked_todoist_or_skips_the_tasks(
    session, db, install, monkeypatch, linked
):
    made = []

    def create(self, data, marker):
        made.append(self.session.headers["Authorization"])
        return f"task-{len(made)}"

    monkeypatch.setattr(Todoist, "create", create)
    monkeypatch.setattr(Todoist, "find", lambda self, marker: None)
    monkeypatch.setattr(Todoist, "exists", lambda self, external_id: True)
    monkeypatch.setenv("TODOIST_TOKEN", "owner-token")
    calendar = FakeTool("calendar.create_event")
    agent = ForgeAgent(
        calendar=lambda: calendar,
        discord=lambda: open_discord("forge"),
        llm=FakeLLM(),
        db=db,
    )
    installation = install(agent="forge")
    ws = session.scalars(select(Workspace.id)).one()
    if linked:
        connections.save(session, ws, "todoist", SECRET)
    runner = Runner([agent], db=db)
    runner.submit(installation, {"text": TEXT})
    run = session.scalars(select(Run)).one()

    card = runner.card(run.id)
    assert any(x.startswith("할 일:") for x in card["planned"])
    assert any("Todoist 연결이 없어" in x for x in card["summary"]) != linked
    assert runner.decide(run.id, approved=True, by="user-1") == S.SUCCEEDED
    session.refresh(run)
    assert made == ([f"Bearer {SECRET}"] * len(made) if linked else [])
    assert bool(made) == linked and not calendar.created
    local = session.scalars(select(ForgeTodo)).all()
    assert bool(local) != linked and all(row.due_at for row in local)


class Answer:
    def __init__(self, status, body=None):
        self.status_code, self.ok, self.body = status, status < 400, body

    def json(self):
        return self.body


def _event(organizer, summary="globee-code", **more):
    return {"summary": summary, "organizer": {"email": organizer}, **more}


@pytest.mark.parametrize(
    ("status", "role", "events", "error"),
    [
        (200, "writer", [_event(CALENDAR)], None),
        (200, "writer", [_event("ME@example.com")], None),
        (200, "writer", [_event("attacker@example.com")], InvalidInput),  # 초대
        (200, "writer", [_event(CALENDAR, "globee-code 와 다른 글")], InvalidInput),
        (200, "writer", [], InvalidInput),
        (200, "reader", [_event(CALENDAR)], InvalidInput),
        (404, "writer", [], InvalidInput),
        (400, "writer", [], LookupUnavailable),
    ],
)
def test_calendar_needs_an_event_of_its_own_with_the_code(
    monkeypatch, status, role, events, error
):
    body = {"accessRole": role, "items": events}
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_FILE", "key.json")
    monkeypatch.setattr(
        google_calendar.Credentials, "from_service_account_file", lambda *a, **k: None
    )
    monkeypatch.setattr(google_calendar, "AuthorizedSession", lambda credentials: None)
    monkeypatch.setattr(
        google_calendar.GoogleCalendar,
        "_read",
        lambda self, *a, **k: Answer(status, body),
    )

    if error is None:
        google_calendar.check_owner(CALENDAR, "globee-code")
    else:
        with pytest.raises(error):
            google_calendar.check_owner(CALENDAR, "globee-code")


@pytest.mark.parametrize(
    ("status", "error"),
    [(200, None), (401, InvalidInput), (404, InvalidInput), (503, LookupUnavailable)],
)
def test_todoist_token_check(monkeypatch, status, error):
    asked = []

    def get(self, url, **kwargs):
        asked.append(url)
        return Answer(status)

    monkeypatch.setattr(todoist_adapter.Session, "get", get)
    if error is None:
        todoist_adapter.check_token(SECRET, "p1")
        assert asked == ["https://api.todoist.com/api/v1/projects/p1"]
    else:
        with pytest.raises(error):
            todoist_adapter.check_token(SECRET, None)
