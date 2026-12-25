"""다른 글로브로 넘기기. 같은 주인의 같은 에이전트에게만 간다."""

from contextlib import nullcontext
from uuid import uuid4

import pytest
from sqlalchemy import select

from globee.agents.fake import FakeAgent
from globee.core.contract import PlatformContext, Question
from globee.core.errors import HandoffRefused, HandoffUnknown, InvalidInput
from globee.core.models import AgentInstallation, Run, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus as S

SECRET = "비밀 글"


class Forge(FakeAgent):
    """payload에 to가 있으면 그 글로브로 넘긴다."""

    def __init__(self):
        super().__init__()
        self.results = []
        self.receive = None  # 넘겨받을 때 대신 할 일

    def accept(self, ctx, payload):
        if "to" in payload:
            self.results.append(ctx.handoff(payload["to"], {"text": payload["text"]}))
            return "넘김"
        if self.receive:
            self.receive(ctx)
        return super().accept(ctx, payload)


@pytest.fixture
def agent():
    return Forge()


@pytest.fixture
def runner(session, agent):
    return Runner([agent], db=lambda: nullcontext(session))


@pytest.fixture
def globe(session):
    """글로브를 만들고 (글로브 번호, 설치 번호)를 돌려준다."""

    def _make(name, owner="user-1", agent="fake", enabled=True):
        workspace = Workspace(owner_user_id=owner, name=name)
        session.add(workspace)
        session.flush()
        row = AgentInstallation(workspace_id=workspace.id, agent=agent, enabled=enabled)
        session.add(row)
        session.flush()
        return str(workspace.id), row.id

    return _make


@pytest.fixture
def home(globe):
    return globe("나의 방")


@pytest.fixture
def work(globe):
    return globe("회사")


def send(runner, source, to):
    runner.submit(source[1], {"to": to, "text": SECRET})


def runs(session, installation_id):
    query = select(Run.status).where(Run.installation_id == installation_id)
    return list(session.scalars(query))


def targets(runner, source):
    _, ctx = runner._load(source[1])
    return [(t.id, t.name) for t in ctx.handoff_targets()]


def test_hands_over_to_my_other_globe(session, runner, agent, home, work):
    assert targets(runner, home) == [(work[0], "회사")]

    send(runner, home, work[0])

    [result] = agent.results
    assert result.run_failed is False
    assert result.accepted_id == agent.inbox[0]["id"]
    assert agent.inbox[0]["installation_id"] == str(work[1])
    # 받는 쪽에서 승인을 새로 받는다
    assert runs(session, work[1]) == [S.WAITING_APPROVAL]
    assert agent.external == {}


@pytest.mark.parametrize("where", ["self", "off", "no_agent", "stranger", "x", "none"])
def test_cannot_go_anywhere_else(session, runner, agent, globe, home, where):
    places = {
        "self": home[0],
        "off": globe("꺼짐", enabled=False)[0],
        "no_agent": globe("다른 에이전트", agent="dog")[0],
        "stranger": globe("남의 방", owner="user-2")[0],
        "x": "엉뚱한 값",
        "none": str(uuid4()),
    }
    assert targets(runner, home) == []

    with pytest.raises(HandoffRefused) as caught:
        send(runner, home, places[where])

    assert agent.inbox == []
    assert SECRET not in str(caught.value) and str(places[where]) not in str(
        caught.value
    )


def test_checked_again_when_handing_over(session, runner, agent, home, work):
    [(chosen, _)] = targets(runner, home)
    session.get(AgentInstallation, work[1]).enabled = False
    session.flush()

    with pytest.raises(HandoffRefused):
        send(runner, home, chosen)
    assert agent.inbox == []


@pytest.mark.parametrize(
    ("error", "raised"),
    [(InvalidInput, HandoffRefused), (OSError, HandoffUnknown)],
)
def test_receiver_accept_fails(runner, agent, home, work, caplog, error, raised):
    def receive(ctx):
        raise error(SECRET)

    agent.receive = receive

    with pytest.raises(raised) as caught:
        send(runner, home, work[0])
    assert SECRET not in str(caught.value) + caplog.text


@pytest.mark.parametrize("broken", ["approval_card", "collect", "business_key"])
def test_accepted_but_run_failed(
    monkeypatch, runner, agent, home, work, caplog, broken
):
    original = getattr(agent, broken)

    def fail(arg):
        # 보내는 곳도 같은 에이전트라서 받는 곳의 일만 고장 낸다
        if broken == "collect" and arg.installation_id != str(work[1]):
            return original(arg)
        raise RuntimeError(SECRET)

    monkeypatch.setattr(agent, broken, fail)

    send(runner, home, work[0])

    assert agent.results[0].run_failed is True
    assert len(agent.inbox) == 1
    assert SECRET not in caplog.text


def test_not_run_yet_is_not_a_failure(session, runner, agent, home, work):
    agent.run_on_accept = False

    send(runner, home, work[0])

    assert agent.results[0].run_failed is False
    assert runs(session, work[1]) == []


def test_receiver_cannot_send_it_back(runner, agent, home, work):
    agent.receive = lambda ctx: ctx.handoff(home[0], {"text": SECRET})

    with pytest.raises(HandoffUnknown):
        send(runner, home, work[0])
    assert agent.inbox == []


def test_only_accept_can_hand_over(monkeypatch, runner, agent, home, work):
    refused = []

    def try_it(ctx):
        with pytest.raises(RuntimeError):
            ctx.handoff(work[0], {"text": SECRET})
        refused.append(ctx.handoff_targets()[0].name)
        return []

    monkeypatch.setattr(agent, "questions", try_it, raising=False)
    monkeypatch.setattr(agent, "overview", lambda ctx: [], raising=False)
    build = agent.build_graph
    monkeypatch.setattr(agent, "build_graph", lambda ctx: (try_it(ctx), build(ctx))[1])

    assert runner.questions(home[1]) == []
    runner.submit(home[1], {"text": "안녕"})
    assert refused == ["회사", "회사"]


def test_answering_a_question_hands_over(session, runner, agent, home, work):
    agent.questions = lambda ctx: [
        Question(
            "1:where",
            "어디로?",
            options={t.id: t.name for t in ctx.handoff_targets()},
        )
    ]
    agent.overview = lambda ctx: []  # 둘 다 있어야 질문을 읽는다

    [question] = runner.questions(home[1])
    assert list(question.options.values()) == ["회사"]
    send(runner, home, targets(runner, home)[0][0])
    assert runs(session, work[1]) == [S.WAITING_APPROVAL]


def test_a_context_made_by_hand_still_works():
    ctx = PlatformContext(workspace_id="w", installation_id="i", config=None)

    assert ctx.handoff_targets() == []
    with pytest.raises(RuntimeError):
        ctx.handoff("x", {})
