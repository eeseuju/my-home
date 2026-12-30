"""두 사람 시험: 남의 글로브에는 주인의 연결이 열리지 않는다."""

from contextlib import nullcontext
from datetime import datetime
from threading import get_ident
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from langgraph.graph import END, START
from sqlalchemy import select

from globee.adapters import google_calendar, google_sheets
from globee.adapters.discord import open_discord
from globee.adapters.google_calendar import open_calendar
from globee.adapters.local_calendar import LocalCalendar
from globee.adapters.todoist import open_todoist
from globee.core import connections, store
from globee.core.connections import ConnectionMissing, in_globe, lookup
from globee.core.contract import Step
from globee.core.errors import InvalidInput, RejectedError
from globee.core.models import AgentInstallation, Connection, Workspace
from globee.core.outbox import SEOUL
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from tests.fake_agent import FakeAgent

NOON = datetime(2027, 1, 1, 12, 0, tzinfo=SEOUL)
HOOK = "https://discord.com/api/webhooks/"
ENV = {
    "GOOGLE_SERVICE_ACCOUNT_FILE": "key.json",
    "GOOGLE_CALENDAR_ID": "owner-calendar",
    "GOOGLE_SHEET_ID": "owner-sheet",
    "TODOIST_TOKEN": "owner-todoist",
    "TODOIST_PROJECT_ID": "owner-project",
    "DISCORD_WEBHOOK_FAKE": HOOK + "1/owner",
}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    for name in ("GLOBE_OWNER_IDS", "DISCORD_BOT_TOKEN", "DISCORD_CHANNEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CONNECTION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    for module in (google_calendar, google_sheets):
        monkeypatch.setattr(
            module.Credentials, "from_service_account_file", lambda *a, **k: None
        )
        monkeypatch.setattr(module, "AuthorizedSession", lambda credentials: None)


@pytest.fixture
def db(session):
    return lambda: nullcontext(session)


def globe(session, owner, agent="fake"):
    """(글로브 ID, 설치 ID)."""
    row = Workspace(owner_user_id=owner, name=owner)
    session.add(row)
    session.flush()
    installation = AgentInstallation(workspace_id=row.id, agent=agent)
    session.add(installation)
    session.flush()
    return row.id, installation.id


def calendar_id():
    return google_calendar.open_calendar().calendar_id


def sheet_id():
    return google_sheets.open_sheet().sheet_id


def todoist_token():
    return open_todoist().session.headers["Authorization"].removeprefix("Bearer ")


def webhook():
    return open_discord("fake").url


OPENERS = [calendar_id, sheet_id, todoist_token, webhook]
MINE = ["owner-calendar", "owner-sheet", "owner-todoist", HOOK + "1/owner"]
THEIRS = ["their-calendar", "their-sheet", "their-todoist", HOOK + "2/theirs"]
SERVICES = ["google_calendar", "google_sheet", "todoist", "discord"]


@pytest.mark.parametrize("opener", [sheet_id, todoist_token])
def test_stranger_cannot_open_owner_tools(session, db, opener):
    stranger, _ = globe(session, "stranger")
    with in_globe(db, stranger), pytest.raises(ConnectionMissing):
        opener()


def test_stranger_gets_the_app_calendar_not_the_owners(session, db):
    stranger, _ = globe(session, "stranger")
    with in_globe(db, stranger):
        opened = open_calendar()
    assert isinstance(opened, LocalCalendar) and opened.workspace_id == stranger
    assert not hasattr(opened, "calendar_id") and not hasattr(opened, "session")


def test_stranger_gets_a_discord_without_the_owner_address(session, db):
    """글 올리기를 건너뛰는 빈 것을 받는다. 주인의 웹훅은 들어 있지 않다."""
    stranger, _ = globe(session, "stranger")
    with in_globe(db, stranger):
        opened = open_discord("fake")
    assert not hasattr(opened, "url") and not hasattr(opened, "session")
    with pytest.raises(ConnectionMissing):
        opened.notify("x")


@pytest.mark.parametrize("who", ["demo-user", "login-id"])
def test_owner_opens_env_tools(session, db, monkeypatch, who):
    monkeypatch.setenv("GLOBE_OWNER_IDS", "other, login-id")
    mine, _ = globe(session, who)
    with in_globe(db, mine):
        assert [opener() for opener in OPENERS] == MINE
    assert [opener() for opener in OPENERS] == MINE  # 글로브 밖(명령줄)


def test_each_globe_opens_its_own_connection(session, db):
    mine, _ = globe(session, "demo-user")
    theirs, _ = globe(session, "stranger")
    for service, value in zip(SERVICES, THEIRS, strict=True):
        connections.save(session, theirs, service, value)
    stored = session.scalars(select(Connection.secret)).all()
    assert not any("their" in secret for secret in stored)  # 평문으로 두지 않는다
    with in_globe(db, theirs):
        assert [opener() for opener in OPENERS] == THEIRS
        assert open_todoist().project_id is None  # 주인의 프로젝트 번호를 쓰지 않는다
    with in_globe(db, mine):
        assert [opener() for opener in OPENERS] == MINE


def test_lost_key_does_not_fall_back_to_env(session, db, monkeypatch):
    mine, _ = globe(session, "demo-user")
    connections.save(session, mine, "todoist", "linked")
    monkeypatch.setenv("CONNECTION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with in_globe(db, mine), pytest.raises(ConnectionMissing):
        todoist_token()


class Probe(FakeAgent):
    """에이전트가 불리는 곳마다 어느 연결이 열리는지 적는다."""

    def __init__(self):
        super().__init__()
        self.seen = {}
        self.threads = set()
        self.fail = False

    def probe(self, where):
        try:
            found = lookup("todoist") or "env"
        except ConnectionMissing:
            found = "denied"
        self.seen.setdefault(where, set()).add(found)
        self.threads.add(get_ident())

    def accept(self, ctx, payload):
        self.probe("accept")
        return super().accept(ctx, payload)

    def collect(self, ctx):
        self.probe("collect")
        return super().collect(ctx)

    def build_graph(self, ctx):
        self.probe("build_graph")
        graph = super().build_graph(ctx)

        def execute(state):
            ctx.execute(
                [Step("fake.create_note", {"title": t}, t) for t in ("하나", "둘")]
            )
            return {}

        graph.nodes["execute"].runnable.func = execute
        # 두 노드를 나란히 두어 LangGraph가 다른 스레드에서 돌리게 한다
        for name in ("left", "right"):
            graph.add_node(name, lambda state, name=name: self.probe(name) or {})
            graph.add_edge(START, name)
            graph.add_edge(name, END)
        return graph

    def approval_card(self, state):
        self.probe("approval")
        return super().approval_card(state)

    def actions(self, ctx):
        self.probe("actions")
        [action] = super().actions(ctx).values()

        def watched(name, call):
            def run(*args):
                self.probe(name)
                if name == "do" and self.fail and args[0]["title"] == "둘":
                    raise RejectedError("거절")  # 첫째를 되돌리게 한다
                return call(*args)

            return run

        names = ("do", "undo", "verify", "find_existing")
        wrapped = {n: watched(n, getattr(action, n)) for n in names}
        return {action.name: type(action)(name=action.name, **wrapped)}

    def records(self, ctx):
        self.probe("records")
        return []

    def questions(self, ctx):
        self.probe("questions")
        return []

    def overview(self, ctx):
        self.probe("overview")
        return []

    def view(self, ctx, query):
        self.probe("view")
        return {}

    def cleanup(self, ctx):
        self.probe("cleanup")


@pytest.mark.parametrize(
    ("owner", "linked", "expected"),
    [("demo-user", None, "env"), ("stranger", None, "denied"), ("x", "own", "own")],
)
def test_every_call_into_an_agent_knows_the_globe(session, db, owner, linked, expected):
    agent = Probe()
    runner = Runner([agent], db=db)
    agent_name = agent.name
    workspace, installation = globe(session, owner, agent_name)
    if linked:
        connections.save(session, workspace, "todoist", linked)
    runner.send = lambda name, text: agent.probe("notify")

    runner.submit(installation, {"text": "메모"})
    [run_id] = runner.run_pending(installation)
    runner.send_notifications(NOON)
    runner.card(run_id)
    runner.decide(run_id, approved=True, by="user-1")
    agent.fail = True
    runner.submit(installation, {"text": "또"})
    failed = _waiting(session, installation)
    assert runner.decide(failed, approved=True, by="user-1") == S.COMPENSATED
    runner.retry(failed)
    runner.records(workspace)
    runner.questions(installation)
    runner.overview(installation)
    runner.view(installation, {})
    session.get(AgentInstallation, installation).enabled = False
    session.flush()
    runner.run_scheduled(agent_name)

    hooks = {
        "accept", "collect", "build_graph", "left", "right", "approval", "actions",
        "do", "undo", "verify", "find_existing", "records", "questions", "overview",
        "view", "cleanup", "notify",
    }  # fmt: skip
    assert agent.seen == {hook: {expected} for hook in hooks}
    assert lookup("todoist") is None  # 끝나면 남지 않는다
    assert agent.threads - {get_ident()}  # 다른 스레드에서도 전달됐다


def _waiting(session, installation):
    return store.waiting_runs(session, installation)[0]


@pytest.mark.parametrize("value", ["", "  \n"])
def test_blank_value_is_not_saved(session, value):
    with pytest.raises(InvalidInput):
        connections.save(session, uuid4(), "todoist", value)
    assert session.scalar(select(Connection)) is None
