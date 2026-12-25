"""끝난 지 7일 지난 실행의 멈춘 지점 지우기."""

from contextlib import nullcontext
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from globee.agents.fake import FakeAgent
from globee.core import store
from globee.core.models import Audit, Run
from globee.core.runner import RetryUnavailable, Runner
from globee.core.states import RunStatus as S


@pytest.fixture
def agent():
    return FakeAgent()


@pytest.fixture
def runner(session, agent):
    return Runner([agent], db=lambda: nullcontext(session))


@pytest.fixture
def start(runner, install):
    def _start():
        installation = install(uuid4().hex)
        runner.submit(installation, {"text": "안녕"})
        [run_id] = runner.run_pending(installation)
        return run_id

    return _start


def age(session, days, *run_ids):
    session.execute(
        update(Run)
        .where(Run.id.in_(run_ids))
        .values(updated_at=func.now() - timedelta(days=days))
    )


def saved(runner, run_id):
    config = {"configurable": {"thread_id": f"fake:{run_id}"}}
    return runner.checkpointer.get_tuple(config) is not None


def test_only_runs_finished_over_seven_days_ago(session, runner, start):
    old, recent, waiting = start(), start(), start()
    for run_id in (old, recent):
        runner.decide(run_id, approved=False, by="user-1")
    age(session, 8, old, waiting)
    age(session, 6, recent)

    assert runner.purge_checkpoints() == [old]
    assert [saved(runner, run_id) for run_id in (old, recent, waiting)] == [
        False,
        True,
        True,
    ]
    assert runner.purge_checkpoints() == []  # 지운 것은 다시 고르지 않는다
    assert runner.decide(waiting, approved=True, by="user-1") == S.SUCCEEDED


def test_manual_required_is_kept(session, runner, start):
    run_id = start()
    runner.decide(run_id, approved=True, by="user-1")
    session.execute(
        update(Run).where(Run.id == run_id).values(status=S.MANUAL_REQUIRED)
    )
    age(session, 8, run_id)

    assert runner.purge_checkpoints() == []
    assert saved(runner, run_id)


def test_forget_takes_only_that_finished_work(session, runner, start):
    done, other, waiting = start(), start(), start()
    for run_id in (done, other):
        runner.decide(run_id, approved=False, by="user-1")

    for run_id in (done, waiting):
        run = store.get_run(session, run_id)
        runner._load(run.installation_id)[1].forget(run.business_key)

    assert [saved(runner, run_id) for run_id in (done, other, waiting)] == [
        False,
        True,
        True,
    ]


def test_record_stays_and_retry_is_unavailable(
    monkeypatch, session, runner, agent, start
):
    run_id = start()
    runner.decide(run_id, approved=True, by="user-1")
    session.execute(  # 다시 실행할 수 있는 상태로 둔다
        update(Run).where(Run.id == run_id).values(status=S.FAILED)
    )
    age(session, 8, run_id)
    before = store.get_run(session, run_id).external_ids
    assert runner.purge_checkpoints() == [run_id]

    assert before and store.get_run(session, run_id).external_ids == before
    events = [row["event"] for row in store.list_audit(session, run_id)]
    assert {"status", "tool", "checkpoint_deleted"} <= set(events)
    monkeypatch.setattr(agent, "collect", lambda ctx: [])
    with pytest.raises(RetryUnavailable):
        runner.retry(run_id)
    assert session.scalar(select(func.count()).select_from(Run)) == 1


def test_one_failure_does_not_stop_the_others(
    monkeypatch, session, runner, start, caplog
):
    first, second = start(), start()
    for run_id in (first, second):
        runner.decide(run_id, approved=False, by="user-1")
    age(session, 8, first, second)
    real = runner.checkpointer.delete_thread

    def broken(thread_id):
        if thread_id.endswith(str(first)):
            raise OSError("비밀 원문")
        real(thread_id)

    with monkeypatch.context() as patch:
        patch.setattr(runner.checkpointer, "delete_thread", broken)
        assert runner.purge_checkpoints() == [second]
    assert saved(runner, first) and "비밀 원문" not in caplog.text
    assert runner.purge_checkpoints() == [first]  # 다음 회차에 다시 한다
    assert (
        session.scalar(select(func.count()).where(Audit.event == "checkpoint_deleted"))
        == 2
    )
