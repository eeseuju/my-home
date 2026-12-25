"""일기로 보관, 보관 풀기, 직접 지우기."""
# ruff: noqa: F811  (다른 시험 파일의 fixture를 가져다 쓴다)

import logging
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from globee.agents.forge import ForgeConfig, store
from globee.agents.forge.models import ForgeReport, ForgeSubmission
from globee.core.contract import PlatformContext
from globee.core.db import engine, migrate
from globee.core.errors import InvalidInput, RejectedError
from globee.core.models import AgentInstallation, Run, Workspace
from globee.core.runner import RetryUnavailable
from globee.core.states import RunStatus
from tests.agents.forge.test_graph import (
    RAW_MARKER,
    REPORT_MARKER,
    TEXT,
    FakeLLM,
    answer,
    db,  # noqa: F401
    keys,  # noqa: F401
    make_runner,
)


def context(installation_id) -> PlatformContext:
    return PlatformContext(
        workspace_id="", installation_id=str(installation_id), config=ForgeConfig()
    )


@pytest.fixture
def ctx(install):
    return context(install(agent="forge"))


def make(ctx, db, body=TEXT, **llm) -> str:
    """실행 없이 정리까지 마친 글."""
    sid = store.accept(ctx, {"text": body}, db)
    llm = FakeLLM(answer(**llm))
    return store.extract(ctx.installation_id, sid, llm, db)


def act(ctx, db, report_id, action, days=7):
    return store.manage(ctx, {"report": report_id, "action": action}, db, days)


def get(session, report_id):
    return session.get(ForgeReport, UUID(report_id), populate_existing=True)


def expire(session):
    past = datetime.now(UTC) - timedelta(days=2)
    session.execute(update(ForgeSubmission).values(created_at=past))
    session.execute(
        update(ForgeReport)
        .where(ForgeReport.delete_after.is_not(None))
        .values(delete_after=past)
    )


def test_keep_survives_purge_and_unkeep_starts_a_new_deadline(session, db, ctx):
    report_id = make(ctx, db)
    for _ in range(2):
        assert act(ctx, db, report_id, "keep") == report_id
    assert (get(session, report_id).kept, get(session, report_id).delete_after) == (
        True,
        None,
    )
    expire(session)
    store.purge(ctx.installation_id, db)
    assert get(session, report_id)

    act(ctx, db, report_id, "unkeep", days=3)
    deadline = get(session, report_id).delete_after
    left = deadline - datetime.now(UTC)
    assert timedelta(days=2) < left < timedelta(days=4)
    act(ctx, db, report_id, "unkeep", days=30)  # 두 번 눌러도 안 늘어난다
    assert get(session, report_id).delete_after == deadline
    expire(session)
    store.purge(ctx.installation_id, db)
    assert get(session, report_id) is None


def test_unkeep_of_a_plain_report_keeps_its_deadline(session, db, ctx):
    report_id = make(ctx, db)
    before = get(session, report_id).delete_after
    act(ctx, db, report_id, "unkeep", days=30)
    assert get(session, report_id).delete_after == before


def test_delete_removes_both_rows_even_for_a_diary(session, db, ctx):
    report_id = make(ctx, db)
    act(ctx, db, report_id, "keep")
    act(ctx, db, report_id, "delete")
    assert session.scalars(select(ForgeReport.id)).all() == []
    assert session.scalars(select(ForgeSubmission.id)).all() == []
    with pytest.raises(InvalidInput, match="찾을 수 없어요"):
        act(ctx, db, report_id, "delete")


def test_safety_stop_and_handed_over_texts(session, db, ctx):
    stopped = make(ctx, db, risk="possible")
    with pytest.raises(InvalidInput, match="안전 중단"):
        act(ctx, db, stopped, "keep")
    act(ctx, db, stopped, "delete")

    report_id = make(ctx, db)
    for state in ("moving", "moved"):
        session.execute(update(ForgeReport).values(move_state=state))
        with pytest.raises(InvalidInput, match="보관할 수 없어요"):
            act(ctx, db, report_id, "keep")
        with pytest.raises(InvalidInput, match="지울 수 없어요"):
            act(ctx, db, report_id, "delete")
    assert get(session, report_id)


def test_other_globe_other_key_and_bad_input(
    session, db, ctx, install, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    report_id = make(ctx, db)
    other = context(install(name="other", agent="forge"))
    errors = []
    for action in ("keep", "unkeep", "delete"):
        for who, target in ((other, report_id), (ctx, str(uuid4()))):
            with pytest.raises(InvalidInput) as error:
                act(who, db, target, action)
            errors.append(str(error.value))
    with monkeypatch.context() as patch:
        patch.setenv("FORGE_ENCRYPTION_KEY", Fernet.generate_key().decode())
        with pytest.raises(InvalidInput) as error:
            act(ctx, db, report_id, "delete")
        errors.append(str(error.value))
    assert set(errors) == {"정리 결과를 찾을 수 없어요"}

    for payload in (
        {"report": report_id},
        {"report": report_id, "action": RAW_MARKER},
        {"report": report_id, "action": ["keep"]},
        {"report": RAW_MARKER, "action": "keep"},
        {"action": "delete"},
    ):
        with pytest.raises(InvalidInput) as error:
            store.manage(ctx, payload, db)
        assert str(error.value) == "올바른 요청이 아니에요"
    assert get(session, report_id).kept is False
    assert RAW_MARKER not in caplog.text and REPORT_MARKER not in caplog.text


@pytest.mark.parametrize(
    "status, message",
    [
        (RunStatus.WAITING_APPROVAL, "먼저 거절"),
        (RunStatus.RECEIVED, "아직 처리 중"),
        (RunStatus.EXECUTING, "아직 처리 중"),
        (RunStatus.COMPENSATING, "아직 처리 중"),
    ],
)
def test_delete_waits_for_the_run(session, db, ctx, status, message):
    report_id = make(ctx, db)
    session.add(
        Run(
            installation_id=UUID(ctx.installation_id),
            business_key=session.scalars(select(ForgeSubmission.input_key)).one(),
            attempt=1,
            status=status,
        )
    )
    session.flush()
    with pytest.raises(InvalidInput, match=message):
        act(ctx, db, report_id, "delete")
    assert get(session, report_id)


def test_full_path_through_the_runner(session, db, install, caplog):
    caplog.set_level(logging.DEBUG)
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")

    def runs():
        return session.scalars(
            select(Run).filter_by(installation_id=inst_id).order_by(Run.attempt)
        ).all()

    def send(action):
        report_id = session.scalars(select(ForgeReport.id)).one()
        runner.submit(inst_id, {"report": str(report_id), "action": action})

    runner.submit(inst_id, {"text": TEXT})
    with pytest.raises(InvalidInput, match="먼저 거절"):
        send("delete")
    send("keep")
    send("unkeep")
    send("keep")
    assert [r.status for r in runs()] == [RunStatus.WAITING_APPROVAL]
    runner.decide(runs()[0].id, approved=False, by="owner")
    send("delete")
    assert len(runs()) == 1
    assert session.scalars(select(ForgeSubmission.id)).all() == []

    runner.submit(inst_id, {"text": TEXT})
    assert [(r.attempt, r.status) for r in runs()] == [
        (1, RunStatus.REJECTED),
        (2, RunStatus.WAITING_APPROVAL),
    ]
    assert not tools.todoist.created
    assert RAW_MARKER not in caplog.text and REPORT_MARKER not in caplog.text


def test_retrying_an_old_failed_run_brings_nothing_back(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")

    def broken(start, end):
        raise RejectedError("calendar")

    tools.calendar.busy = broken  # 정리를 저장한 뒤에 실패한다
    runner.submit(inst_id, {"text": TEXT})
    old = session.scalars(select(Run)).one()
    assert old.status == RunStatus.FAILED
    report_id = session.scalars(select(ForgeReport.id)).one()
    runner.submit(inst_id, {"report": str(report_id), "action": "delete"})

    with pytest.raises(RetryUnavailable):  # 지울 때 멈춘 지점 자료도 지웠다
        runner.retry(old.id)
    assert session.scalars(select(Run.id)).all() == [old.id]
    assert session.scalars(select(ForgeSubmission.id)).all() == []
    assert session.scalars(select(ForgeReport.id)).all() == []


def test_delete_forgets_the_checkpoint_of_the_ended_run(session, db, install):
    runner, _, saver, _ = make_runner(db)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run_id = session.scalars(select(Run.id)).one()
    runner.decide(run_id, approved=False, by="owner")
    thread = {"configurable": {"thread_id": f"forge:{run_id}"}}
    assert saver.get_tuple(thread)  # 할 일 제목이 남아 있다

    report_id = session.scalars(select(ForgeReport.id)).one()
    runner.submit(inst_id, {"report": str(report_id), "action": "delete"})
    assert saver.get_tuple(thread) is None


def test_failed_run_can_be_retried(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")
    free = tools.calendar.busy

    def broken(start, end):
        raise RejectedError("calendar")

    tools.calendar.busy = broken
    runner.submit(inst_id, {"text": TEXT})
    old = session.scalars(select(Run.id)).one()
    tools.calendar.busy = free

    new = session.get(Run, runner.retry(old), populate_existing=True)
    assert new.status == RunStatus.WAITING_APPROVAL


@pytest.fixture
def committed():
    """잠금 시험은 연결이 둘 이상 필요해서 임시 공간을 실제로 저장하고 지운다."""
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
            installation = AgentInstallation(workspace_id=globe.id, agent="forge")
            s.add(installation)
            s.flush()
            installation_id = installation.id
        yield open_db, context(installation_id)
    finally:
        with Session(bound) as s, s.begin():
            s.execute(text(f"drop schema {schema} cascade"))


def in_thread(work):
    """다른 연결에서 돌린다. 잠금에 막혀 기다리는 것까지 확인한다."""
    errors: list[Exception] = []

    def target():
        try:
            work()
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join(1)
    assert thread.is_alive(), errors
    return thread, errors


@pytest.mark.parametrize("what", ["delete", "answer"])
def test_report_is_not_locked_before_its_submission(session, committed, what):
    open_db, ctx = committed
    report_id = make(ctx, open_db)
    with open_db() as s:
        s.execute(
            update(ForgeReport).values(move_state="asked", move_at=datetime.now(UTC))
        )
    with open_db() as s:
        question = store._question_id(s.get_one(ForgeReport, UUID(report_id)))

    def work():
        if what == "delete":
            act(ctx, open_db, report_id, "delete")
        else:
            payload = {"question": question, "answer": store.STAY}
            store.answer(ctx, payload, db=open_db)

    with open_db() as purger:  # purge처럼 접수 행을 먼저 잡는다
        purger.scalars(select(ForgeSubmission).with_for_update()).one()
        thread, errors = in_thread(work)
        # 상대가 정리 행을 먼저 잡았다면 여기서 바로 실패한다
        purger.scalars(select(ForgeReport).with_for_update(nowait=True)).one()
    thread.join(10)
    assert not thread.is_alive() and not errors


def test_resubmit_while_being_deleted_is_accepted_again(session, committed):
    open_db, ctx = committed
    old = store.accept(ctx, {"text": TEXT}, open_db)
    new: list[str] = []
    with open_db() as s:
        row = s.scalars(select(ForgeSubmission).with_for_update()).one()
        thread, errors = in_thread(
            lambda: new.append(store.accept(ctx, {"text": TEXT}, open_db))
        )
        s.delete(row)
    thread.join(10)
    assert not errors, errors
    assert new and new[0] != old


def test_wrong_key_raises_nothing_new(session, db, ctx, monkeypatch):
    report_id = make(ctx, db)
    monkeypatch.delenv("FORGE_ENCRYPTION_KEY")
    with pytest.raises(RejectedError):
        act(ctx, db, report_id, "delete")
