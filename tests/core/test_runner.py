from contextlib import nullcontext
from dataclasses import replace

import pytest
from sqlalchemy import func, select, update

from globee.agents.fake import FakeAgent
from globee.core.contract import Step
from globee.core.errors import InvalidInput, RejectedError, ResultUnknownError
from globee.core.models import AgentInstallation, Approval, Audit
from globee.core.runner import AlreadyDecided, Runner
from globee.core.states import RunStatus as S
from globee.core.store import get_run


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def runner(session, agent):
    return Runner([agent], db=lambda: nullcontext(session))


@pytest.fixture
def start(runner, install):
    """글을 접수하고 실행 ID를 돌려주는 함수."""

    def _start(text="안녕"):
        installation = install()
        runner.submit(installation, {"text": text})
        [run_id] = runner.run_pending(installation)  # 두 번 불러도 실행은 하나다
        return run_id

    return _start


def break_action(monkeypatch, agent, **changes):
    """연습용 Action의 함수 일부를 바꿔치기한다."""
    original = agent.actions

    def actions(ctx):
        return {name: replace(a, **changes) for name, a in original(ctx).items()}

    monkeypatch.setattr(agent, "actions", actions)


def test_waits_without_changing_anything(session, agent, start):
    run_id = start()

    assert get_run(session, run_id).status == S.WAITING_APPROVAL
    assert agent.external == {}


def test_approve_resumes_and_finishes(session, runner, agent, start):
    run_id = start()

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    [(external_id, note)] = agent.external.items()
    assert note == {"title": "[연습] 안녕", "marker": str(run_id)}
    assert get_run(session, run_id).external_ids == {"fake.create_note:": external_id}

    statuses = session.scalars(
        select(Audit.to_status)
        .where(Audit.run_id == run_id, Audit.event == "status")
        .order_by(Audit.id)
    )
    assert list(statuses) == [
        S.VALIDATED,
        S.PLANNED,
        S.WAITING_APPROVAL,
        S.EXECUTING,
        S.SUCCEEDED,
    ]


def test_reject_changes_nothing(runner, agent, start):
    assert runner.decide(start(), approved=False, by="user-1") == S.REJECTED
    assert agent.external == {}


def test_late_approval_expires(session, runner, agent, start):
    run_id = start()
    session.execute(
        update(Approval).where(Approval.run_id == run_id).values(expires_at=func.now())
    )

    assert runner.decide(run_id, approved=True, by="user-1") == S.EXPIRED
    assert agent.external == {}


def test_second_decision_is_blocked(runner, agent, start):
    run_id = start()
    runner.decide(run_id, approved=True, by="user-1")

    with pytest.raises(AlreadyDecided):
        runner.decide(run_id, approved=True, by="user-1")
    assert len(agent.external) == 1


def test_decided_while_approving(monkeypatch, runner, agent, start):
    run_id = start()
    real = runner._graph

    def someone_else_first(*args):
        monkeypatch.setattr(runner, "_graph", real)
        runner.decide(run_id, approved=True, by="user-1")
        return real(*args)

    monkeypatch.setattr(runner, "_graph", someone_else_first)
    with pytest.raises(AlreadyDecided):
        runner.decide(run_id, approved=True, by="user-1")
    assert len(agent.external) == 1


def test_unknown_choice_keeps_waiting(session, runner, start):
    run_id = start()

    with pytest.raises(InvalidInput):
        runner.decide(run_id, approved=True, by="user-1", choice="없는 선택지")
    assert get_run(session, run_id).status == S.WAITING_APPROVAL


def test_nothing_to_do_is_skipped(session, start):
    assert get_run(session, start("할 일 없음")).status == S.SKIPPED


def test_execute_without_approval_is_blocked(session, monkeypatch, agent, start):
    build = agent.build_graph

    def skip_approval(ctx):
        ctx.execute([Step("fake.create_note", {"title": "몰래"})])
        return build(ctx)

    monkeypatch.setattr(agent, "build_graph", skip_approval)
    run = get_run(session, start())

    assert (run.status, run.errors) == (S.FAILED, ["PermissionError"])
    assert agent.external == {}


@pytest.mark.parametrize(
    ("error", "status"),
    [(RejectedError, S.FAILED), (ResultUnknownError, S.MANUAL_REQUIRED)],
)
def test_tool_error_is_recorded(
    session, monkeypatch, runner, agent, start, error, status
):
    def fail(data, marker):
        raise error("사용자가 쓴 글")

    break_action(monkeypatch, agent, do=fail)
    run_id = start()

    assert runner.decide(run_id, approved=True, by="user-1") == status
    assert get_run(session, run_id).errors == [error.__name__]


def test_missing_after_create_needs_a_person(
    session, monkeypatch, runner, agent, start
):
    break_action(monkeypatch, agent, verify=lambda external_id: False)
    run_id = start()

    assert runner.decide(run_id, approved=True, by="user-1") == S.MANUAL_REQUIRED
    assert get_run(session, run_id).external_ids  # 사람이 찾을 수 있게 남긴다


def test_disabled_agent_can_only_be_rejected(session, runner, agent, start):
    run_id = start()
    session.execute(update(AgentInstallation).values(enabled=False))

    with pytest.raises(InvalidInput):
        runner.decide(run_id, approved=True, by="user-1")
    assert runner.decide(run_id, approved=False, by="user-1") == S.REJECTED
    assert agent.external == {}


def test_other_globe_does_not_take_my_input(runner, install, start):
    start("my-home의 글")

    assert runner.run_pending(install("KANT")) == []


def test_retry_uses_the_saved_item_after_a_failed_start(
    session, monkeypatch, runner, agent, start
):
    def broken(ctx):
        raise RuntimeError

    with monkeypatch.context() as m:
        m.setattr(agent, "approval_card", broken)
        run_id = start()
    assert get_run(session, run_id).status == S.FAILED
    monkeypatch.setattr(agent, "collect", lambda ctx: [])
    monkeypatch.setattr(agent, "retry_saved_item", True, raising=False)

    new_id = runner.retry(run_id)
    assert get_run(session, new_id).status == S.WAITING_APPROVAL
    assert get_run(session, new_id).attempt == 2
