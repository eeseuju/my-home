"""접수한 매물 글 지우기."""
# ruff: noqa: F811  (test_dog.py의 fixture를 가져다 쓴다)

import os
import threading
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from globee.agents.dog import DogAgent, DogConfig
from globee.agents.dog.models import DogAsk, DogCheck, DogListing, DogTradeMonth
from globee.core.contract import PlatformContext
from globee.core.db import engine, migrate
from globee.core.errors import InvalidInput
from globee.core.models import AgentInstallation, Run, Workspace
from globee.core.runner import RetryUnavailable
from globee.core.states import RunStatus as S
from tests.agents.dog.test_dog import (
    INFO,
    TEXT,
    _kept,
    calendar,  # noqa: F401
    installation,  # noqa: F401
    openai,  # noqa: F401
    runner,  # noqa: F401
    todo,  # noqa: F401
)


def delete(runner, installation, listing):
    return runner.submit(installation, {"listing": listing, "action": "delete"})


def left(session, model):
    return session.scalars(select(model)).all()


def runs(session):
    return [
        (r.attempt, r.status)
        for r in session.scalars(select(Run).order_by(Run.attempt))
    ]


def test_delete_after_reject_then_same_text_is_checked_again(
    session, runner, installation
):
    listing = runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    with pytest.raises(InvalidInput, match="먼저 거절"):
        delete(runner, installation, listing)
    runner.decide(run_id, approved=False, by="user-1")
    [record] = runner.agents["dog"].records(runner._load(installation)[1])
    assert record.id == listing

    assert delete(runner, installation, record.id) == listing
    assert left(session, DogListing) == left(session, DogCheck) == []
    assert left(session, DogTradeMonth)  # 공용 실거래가는 남는다
    assert runner.records(runner._load(installation)[1].workspace_id) == ([], [])

    assert runner.submit(installation, {"text": TEXT}) != listing
    assert len(runner.run_pending(installation)) == 1
    assert runs(session) == [(1, S.REJECTED), (2, S.WAITING_APPROVAL)]


def test_delete_removes_address_from_checkpoint(runner, installation):
    listing = runner.submit(installation, {"text": TEXT})
    [run_id] = runner.run_pending(installation)
    runner.decide(run_id, approved=False, by="user-1")
    assert "OO동 123-4".encode() in _kept(runner)
    delete(runner, installation, listing)

    assert "OO동 123-4".encode() not in _kept(runner)


def test_delete_removes_question(session, runner, openai, installation):
    openai.answer = {**INFO, "area_m2": None, "building_name": None}
    listing = runner.submit(installation, {"text": "OO동 123-4 빌라 전세 2억 9천"})
    runner.run_pending(installation)
    assert left(session, DogAsk)

    delete(runner, installation, listing)
    assert left(session, DogAsk) == [] and runner.questions(installation) == []


def test_retrying_old_failed_run_brings_nothing_back(
    session, runner, public, openai, installation
):
    public.broken = public.response("", 503)
    listing = runner.submit(installation, {"text": TEXT})
    [old] = runner.run_pending(installation)
    delete(runner, installation, listing)

    with pytest.raises(RetryUnavailable):  # 지난번 대상이 지워져 다시 할 것이 없다
        runner.retry(old)

    assert runs(session) == [(1, S.FAILED)]
    assert left(session, DogListing) == [] and len(openai.sent) == 1


@pytest.mark.parametrize(
    "status", [S.RECEIVED, S.VALIDATED, S.PLANNED, S.EXECUTING, S.COMPENSATING]
)
def test_delete_waits_for_the_run(session, runner, installation, status):
    listing = runner.submit(installation, {"text": TEXT})
    key = session.scalars(select(DogListing.business_key)).one()
    session.add(Run(installation_id=installation, business_key=key, status=status))
    session.flush()

    with pytest.raises(InvalidInput, match="아직 처리 중"):
        delete(runner, installation, listing)
    assert left(session, DogListing)


def test_other_globe_missing_and_bad_request(session, runner, installation, install):
    listing = runner.submit(installation, {"text": TEXT})
    other = install("남의 집", agent="dog")
    for who, target in ((other, listing), (installation, str(uuid4()))):
        with pytest.raises(InvalidInput) as error:
            delete(runner, who, target)
        assert str(error.value) == "매물을 찾을 수 없어요"

    for payload in (
        {"listing": listing},
        {"listing": listing, "action": "keep"},
        {"listing": "비밀", "action": "delete"},
        {"action": "delete"},
    ):
        with pytest.raises(InvalidInput, match="올바른 요청이 아니에요"):
            runner.submit(installation, payload)
    assert left(session, DogListing)


@pytest.fixture
def committed():
    """겹치는 시험은 연결이 둘 이상 필요해서 임시 공간을 실제로 저장하고 지운다."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL이 없음")
    schema = f"test_{uuid4().hex}"
    bound = engine()

    @contextmanager
    def open_db():
        with Session(bound) as s, s.begin():
            s.execute(text(f"set local search_path to {schema}"))
            s.execute(text("set local lock_timeout = '10s'"))
            yield s

    with Session(bound) as s, s.begin():
        s.execute(text(f"create schema {schema}"))
        s.execute(text(f"set local search_path to {schema}"))
        migrate(s.connection())
    try:
        with open_db() as s:
            globe = Workspace(owner_user_id="user-1", name="lock")
            s.add(globe)
            s.flush()
            installed = AgentInstallation(workspace_id=globe.id, agent="dog")
            s.add(installed)
            s.flush()
            ctx = PlatformContext(str(globe.id), str(installed.id), DogConfig())
        yield open_db, ctx
    finally:
        with Session(bound) as s, s.begin():
            s.execute(text(f"drop schema {schema} cascade"))


def test_answer_during_delete_is_refused_without_deadlock(committed):
    open_db, ctx = committed
    agent = DogAgent(db=open_db)
    listing = agent.accept(ctx, {"text": TEXT})
    with open_db() as s:
        # 면적만 모르는 매물. 답하면 다 모여서 매물까지 고친다
        info = {**INFO, "area_m2": None}
        # 물을 때 끝난 실행. 있어야 답한 뒤 매물의 시도 번호를 올린다
        key = s.scalars(select(DogListing.business_key)).one()
        run = Run(installation_id=ctx.installation_id, business_key=key)
        run.status = S.SKIPPED
        s.add(run)
        s.add(
            DogAsk(
                listing_id=listing,
                installation_id=ctx.installation_id,
                info=info,
                field="area_m2",
            )
        )
    errors: list[Exception] = []

    def answer():
        try:
            agent.accept(ctx, {"question": f"{listing}:1", "answer": "49㎡"})
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=answer)
    with open_db() as deleter:  # _delete처럼 매물부터 잡고 지운다
        row = deleter.scalars(select(DogListing).with_for_update()).one()
        thread.start()
        thread.join(0.5)
        assert thread.is_alive(), errors
        deleter.delete(row)
    thread.join(10)

    assert not thread.is_alive()
    assert [type(error) for error in errors] == [InvalidInput], errors


def test_deleted_while_being_resubmitted_is_accepted_again(committed):
    open_db, ctx = committed
    old = DogAgent(db=open_db).accept(ctx, {"text": TEXT})
    deleted = []

    @contextmanager
    def delete_after_insert():
        with open_db() as session:
            scalar = session.scalar

            def interrupted(statement, *args, **kwargs):
                found = scalar(statement, *args, **kwargs)
                if not deleted and getattr(statement, "is_insert", False):
                    with open_db() as other:  # 있는 글이라고 안 직후에 지워진다
                        other.delete(other.scalars(select(DogListing)).one())
                    deleted.append(found)
                return found

            session.scalar = interrupted
            yield session

    new = DogAgent(db=delete_after_insert).accept(ctx, {"text": TEXT})

    assert deleted == [None]
    with open_db() as s:
        assert new == str(s.scalars(select(DogListing.id)).one()) != old
