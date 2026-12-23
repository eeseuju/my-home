import pytest

from globee.agents import AGENTS
from globee.agents.fake import FakeAgent, FakeConfig
from globee.core.contract import Agent, PlatformContext
from globee.core.errors import InvalidInput


@pytest.fixture
def ctx():
    return PlatformContext("globe-1", "install-1", FakeConfig())


@pytest.mark.parametrize("agent", [FakeAgent(), *AGENTS], ids=lambda a: a.name)
def test_agent_follows_contract(agent):
    assert isinstance(agent, Agent)


def test_agent_names_are_unique():
    names = [agent.name for agent in AGENTS]
    assert len(names) == len(set(names))


def test_accept_then_collect(ctx):
    agent = FakeAgent()
    accepted_id = agent.accept(ctx, {"text": " 안녕 "})

    [item] = agent.collect(ctx)
    assert item["text"] == "안녕"
    assert agent.business_key(item) == accepted_id


@pytest.mark.parametrize("payload", [{}, {"text": "  "}, {"text": 123}])
def test_bad_input_is_not_saved(ctx, payload):
    agent = FakeAgent()
    with pytest.raises(InvalidInput):
        agent.accept(ctx, payload)
    assert agent.collect(ctx) == []


def test_action_can_be_found_and_undone(ctx):
    actions = FakeAgent().actions(ctx)
    action = actions["fake.create_note"]
    assert action.name == "fake.create_note"
    assert action.find_existing("run-1") is None

    external_id = action.do({"title": "메모"}, "run-1")
    assert action.find_existing("run-1") == external_id
    assert action.verify(external_id)

    action.undo(external_id)
    assert not action.verify(external_id)
