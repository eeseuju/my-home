"""승인·거절을 표시로 넘긴다. 표시가 실패해도 결정은 그대로다."""

from contextlib import nullcontext

import pytest
from sqlalchemy import func, select, update

from globee.core import store
from globee.core.models import Approval
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from tests.fake_agent import FakeAgent


def waiting(session, runner, installation, text="비밀 메모"):
    runner.submit(installation, {"text": text})
    return store.waiting_runs(session, installation)[0]


@pytest.fixture
def made(session, install):
    sent = []
    runner = Runner(
        [FakeAgent()],
        db=lambda: nullcontext(session),
        feedback=lambda *args: sent.append(args),
    )
    return runner, install(), sent


@pytest.mark.parametrize(
    ("approved", "status"), [(True, S.SUCCEEDED), (False, S.REJECTED)]
)
def test_decision_is_marked_without_text(session, made, approved, status):
    runner, installation, sent = made
    run_id = waiting(session, runner, installation)
    assert runner.decide(run_id, approved, by="user-1", reason="비밀 이유") == status
    assert sent == [(f"fake:{run_id}", approved)]


def test_expired_is_not_marked(session, made):
    runner, installation, sent = made
    run_id = waiting(session, runner, installation)
    session.execute(update(Approval).values(expires_at=func.now()))
    assert runner.decide(run_id, True, by="user-1") == S.EXPIRED
    assert sent == [] and session.scalar(select(Approval.decision)) == "expired"


def test_failing_mark_does_not_stop_the_approval(session, made):
    runner, installation, _ = made

    def fail(*args):
        raise RuntimeError

    runner.feedback = fail
    run_id = waiting(session, runner, installation)
    assert runner.decide(run_id, True, by="user-1") == S.SUCCEEDED
