"""정기 실행과 만료 정리. 정해 둔 시각은 기다리지 않고 작업을 직접 부른다."""

import os
import threading
from contextlib import nullcontext
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from apscheduler.triggers import cron
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import sessionmaker

from globee.agents.dog import DogAgent
from globee.agents.fake import FakeAgent
from globee.core import api, store
from globee.core import runner as runner_module
from globee.core.auth import fixed_token
from globee.core.db import engine, migrate
from globee.core.models import (
    AgentInstallation,
    Approval,
    Audit,
    Run,
    Workspace,
)
from globee.core.runner import AlreadyDecided, Runner
from globee.core.scheduler import create_scheduler
from globee.core.states import RunStatus as S

SEOUL = ZoneInfo("Asia/Seoul")
TOKEN = "t" * 32


def scheduled_agent():
    agent = FakeAgent()
    agent.schedule = "*/5 * * * *"
    return agent


def jobs(scheduler):
    return {job.id: job for job in scheduler.get_jobs()}


def test_registered_jobs():
    scheduler = create_scheduler(Runner([scheduled_agent(), DogAgent()]))
    found = jobs(scheduler)

    assert set(found) == {
        "agent:fake",
        "agent:dog",
        "expire_approvals",
        "close_stale",
        "purge_checkpoints",
    }
    trigger = found["agent:dog"].trigger
    assert str(trigger.timezone) == "Asia/Seoul"
    now = datetime(2026, 12, 24, 10, 2, tzinfo=SEOUL)
    assert trigger.get_next_fire_time(None, now) == now.replace(minute=5)
    for name in ("expire_approvals", "close_stale"):
        assert found[name].trigger.interval == timedelta(minutes=5)


def test_cron_is_read_in_seoul_time(monkeypatch):
    # 컴퓨터 시간대가 달라도 서울 시각이어야 한다
    monkeypatch.setattr(cron, "get_localzone", lambda: ZoneInfo("UTC"))
    agent = scheduled_agent()
    agent.schedule = "30 6 * * *"
    trigger = jobs(create_scheduler(Runner([agent])))["agent:fake"].trigger

    now = datetime(2026, 12, 24, 0, 0, tzinfo=ZoneInfo("UTC"))  # 서울 09:00
    assert trigger.get_next_fire_time(None, now) == datetime(
        2026, 12, 25, 6, 30, tzinfo=SEOUL
    )


def test_agent_without_schedule_has_no_job():
    found = jobs(create_scheduler(Runner([FakeAgent()])))
    assert set(found) == {"expire_approvals", "close_stale", "purge_checkpoints"}


def test_agent_with_run_on_startup_runs_immediately(monkeypatch):
    called = threading.Event()
    agent = scheduled_agent()
    agent.schedule = "0 * * * *"
    agent.run_on_startup = True
    runner = Runner([agent])
    monkeypatch.setattr(runner, "run_scheduled", lambda name: called.set())
    scheduler = create_scheduler(runner)
    scheduler.start()
    try:
        assert called.wait(5)
    finally:
        scheduler.shutdown()


def test_one_failing_job_does_not_stop_the_other(monkeypatch, caplog):
    called = threading.Event()

    def expire_approvals():
        raise RuntimeError("비밀 원문")

    def close_stale():
        called.set()

    runner = Runner([])
    monkeypatch.setattr(runner, "expire_approvals", expire_approvals)
    monkeypatch.setattr(runner, "close_stale", close_stale)
    scheduler = create_scheduler(runner)
    scheduler.start()
    try:
        for job in scheduler.get_jobs():
            job.modify(next_run_time=datetime.now(SEOUL))
        assert called.wait(5)
    finally:
        scheduler.shutdown()
    assert "expire_approvals (RuntimeError)" in caplog.text
    assert "비밀 원문" not in caplog.text


def test_scheduler_lives_only_while_server_runs(monkeypatch):
    made = []

    def create(runner):
        made.append(create_scheduler(runner))
        return made[-1]

    monkeypatch.setattr(api, "create_scheduler", create)
    app = api.create_app(Runner([]), fixed_token(TOKEN, "user-1"))
    TestClient(app).get("/workspaces", headers={})
    assert made == []  # 만들기만 해서는 켜지지 않는다

    with TestClient(app):
        assert made[0].running
    assert not made[0].running


@pytest.fixture
def agent():
    return scheduled_agent()


@pytest.fixture
def runner(session, agent):
    return Runner([agent], db=lambda: nullcontext(session))


def submit(runner, installation, value="안녕"):
    agent, ctx = runner._load(installation)
    agent.accept(ctx, {"text": value})


def test_one_broken_installation_does_not_stop_the_rest(
    session, runner, install, caplog
):
    broken, good, off = install("a"), install("b"), install("c")
    for installation in (broken, good, off):
        submit(runner, installation)
    session.execute(  # 설정이 틀린 설치
        update(AgentInstallation)
        .where(AgentInstallation.id == broken)
        .values(config={"prefix": "비밀 원문" * 10})
    )
    session.execute(
        update(AgentInstallation)
        .where(AgentInstallation.id == off)
        .values(enabled=False)
    )
    assert set(store.find_enabled_installations(session, "fake")) == {broken, good}

    runner.run_scheduled("fake")

    assert list(session.scalars(select(Run.installation_id))) == [good]
    assert "비밀 원문" not in caplog.text


def waiting_run(runner, installation):
    submit(runner, installation)
    [run_id] = runner.run_pending(installation)
    return run_id


def make_old(session, run_id):
    session.execute(
        update(Approval).where(Approval.run_id == run_id).values(expires_at=func.now())
    )


def test_expires_only_old_waiting_approvals(session, runner, agent, install):
    old = waiting_run(runner, install("a"))
    fresh = waiting_run(runner, install("b"))
    make_old(session, old)

    assert runner.expire_approvals() == [old]
    assert runner.expire_approvals() == []

    assert store.get_run(session, old).status == S.EXPIRED
    assert store.get_run(session, fresh).status == S.WAITING_APPROVAL
    approval = session.get(Approval, old, populate_existing=True)
    assert (approval.decision, approval.decided_by) == ("expired", "core")
    assert approval.decided_at is not None
    logged = session.scalars(select(Audit.to_status).where(Audit.run_id == old))
    assert S.EXPIRED in list(logged)
    with pytest.raises(AlreadyDecided):
        runner.decide(old, approved=True, by="user-1")
    assert agent.external == {}


def test_expiry_skips_what_someone_else_just_decided(
    monkeypatch, session, runner, install
):
    run_id = waiting_run(runner, install())
    runner.decide(run_id, approved=False, by="user-1")
    # 만료 대상을 찾은 직후에 사용자가 결정한 경우
    monkeypatch.setattr(store, "find_expired_approvals", lambda session: [run_id])

    assert runner.expire_approvals() == []
    assert store.get_run(session, run_id).status == S.REJECTED


def test_run_pending_isolates_item_error_before_graph(
    monkeypatch, session, runner, agent, install, caplog
):
    installation = install("a")
    submit(runner, installation, "첫 번째")
    submit(runner, installation, "두 번째")
    original = agent.business_key
    calls = 0

    def flaky_key(item):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("비밀 원문")
        return original(item)

    monkeypatch.setattr(agent, "business_key", flaky_key)

    started = runner.run_pending(installation)

    assert len(started) == 1
    assert store.get_run(session, started[0]).status == S.WAITING_APPROVAL
    assert "RuntimeError" in caplog.text
    assert "비밀 원문" not in caplog.text


def test_expire_approvals_isolates_db_error(
    monkeypatch, session, runner, install, caplog
):
    first = waiting_run(runner, install("a"))
    second = waiting_run(runner, install("b"))
    make_old(session, first)
    make_old(session, second)
    original = store.save_decision

    def flaky_save(sess, run_id, *args, **kwargs):
        if run_id == first:
            raise RuntimeError("비밀 원문")
        return original(sess, run_id, *args, **kwargs)

    monkeypatch.setattr(store, "save_decision", flaky_save)

    assert runner.expire_approvals() == [second]
    assert store.get_run(session, first).status == S.WAITING_APPROVAL
    assert store.get_run(session, second).status == S.EXPIRED
    assert "RuntimeError" in caplog.text
    assert "비밀 원문" not in caplog.text


def test_close_stale_isolates_db_error(monkeypatch, session, runner, install, caplog):
    first = waiting_run(runner, install("a"))
    second = waiting_run(runner, install("b"))
    session.execute(
        update(Run)
        .where(Run.id.in_([first, second]))
        .values(status=S.EXECUTING, updated_at=func.now() - timedelta(minutes=11))
    )
    found = [(first, S.EXECUTING), (second, S.EXECUTING)]
    monkeypatch.setattr(store, "find_idle_runs", lambda *a: found)
    original = store.set_status

    def flaky_set(sess, run_id, *args, **kwargs):
        if run_id == first:
            raise RuntimeError("비밀 원문")
        return original(sess, run_id, *args, **kwargs)

    monkeypatch.setattr(store, "set_status", flaky_set)

    assert runner.close_stale() == [second]
    assert store.get_run(session, first).status == S.EXECUTING
    assert store.get_run(session, second).status == S.MANUAL_REQUIRED
    assert "RuntimeError" in caplog.text
    assert "비밀 원문" not in caplog.text


def test_decide_on_expired_approval_records_core_actor(session, runner, install):
    run_id = waiting_run(runner, install("a"))
    make_old(session, run_id)

    result = runner.decide(
        run_id, approved=False, by="user-1", choice=None, reason="늦은 거절"
    )

    assert result == S.EXPIRED
    approval = session.get(Approval, run_id, populate_existing=True)
    assert approval.decision == "expired"
    assert approval.decided_by == "core"
    assert approval.choice is None
    assert approval.reason is None
    audit = session.scalar(
        select(Audit).where(Audit.run_id == run_id, Audit.to_status == S.EXPIRED)
    )
    assert audit is not None
    assert audit.actor == "core"


@pytest.fixture
def real_db():
    """동시 요청은 저장까지 해야 해서 임시 schema를 만들고 끝나면 지운다."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL이 없음")
    schema = f"test_{uuid4().hex}"
    with engine().begin() as conn:
        conn.execute(text(f"create schema {schema}"))
    own = create_engine(
        engine().url, connect_args={"options": f"-c search_path={schema}"}
    )
    try:
        with own.begin() as conn:
            migrate(conn)
        sessions = sessionmaker(own, expire_on_commit=False)
        with sessions.begin() as session:
            globe = Workspace(owner_user_id="user-1", name="my-home")
            session.add(globe)
            session.flush()
            installation = AgentInstallation(workspace_id=globe.id, agent="fake")
            session.add(installation)
        yield sessions, installation.id
    finally:
        own.dispose()
        with engine().begin() as conn:
            conn.execute(text(f"drop schema {schema} cascade"))


def together(*calls):
    """동시에 시작해서 돌려준 값이나 오류를 모은다."""
    start = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def run(number, call):
        start.wait()
        try:
            results[number] = call()
        except Exception as error:
            results[number] = error

    threads = [threading.Thread(target=run, args=pair) for pair in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


def test_two_servers_run_the_same_work_once(real_db):
    sessions, installation = real_db
    shared = scheduled_agent()  # 두 서버가 같은 접수 목록을 본다
    one = Runner([shared], db=sessions.begin)
    two = Runner([shared], db=sessions.begin)
    # 둘 다 대상을 모은 뒤에야 실행을 만들게 한다
    collect, both = shared.collect, threading.Barrier(2)

    def collect_together(ctx):
        items = collect(ctx)
        both.wait(10)
        return items

    shared.collect = collect_together
    for number in range(5):
        submit(one, installation, f"글 {number}")

    results = together(
        lambda: one.run_scheduled("fake"), lambda: two.run_scheduled("fake")
    )

    assert results == [None, None]
    with sessions.begin() as session:
        runs = session.scalars(select(Run.status)).all()
        approvals = session.scalar(select(func.count()).select_from(Approval))
    assert runs == [S.WAITING_APPROVAL] * 5
    assert approvals == 5


@pytest.mark.parametrize("old", [True, False])
def test_expiry_and_approval_at_once(real_db, old):
    sessions, installation = real_db
    shared = scheduled_agent()
    runner = Runner([shared], db=sessions.begin)

    for number in range(10):
        submit(runner, installation, f"글 {number}")
        run_id = runner.run_pending(installation)[-1]  # 앞의 실행도 돌려준다
        if old:
            with sessions.begin() as session:
                make_old(session, run_id)

        expired, decided = together(
            runner.expire_approvals,
            lambda: runner.decide(run_id, approved=True, by="user-1"),
        )

        with sessions.begin() as session:
            status = store.get_run(session, run_id).status
            changes = session.scalars(
                select(Audit.to_status).where(
                    Audit.run_id == run_id, Audit.from_status == S.WAITING_APPROVAL
                )
            ).all()
        assert changes == [S.EXPIRED if old else S.EXECUTING]  # 한쪽만 이긴다
        if old:
            assert status == S.EXPIRED
            assert isinstance(expired, list)  # 진 쪽도 오류 없이 넘어간다
            assert (expired == [run_id]) != (decided == S.EXPIRED)
        else:
            assert (expired, decided, status) == ([], S.SUCCEEDED, S.SUCCEEDED)


@pytest.mark.parametrize("job", ["expire_approvals", "close_stale"])
def test_cleanup_skips_locked_row(monkeypatch, real_db, caplog, job):
    sessions, installation = real_db
    monkeypatch.setattr(runner_module, "LOCK_TIMEOUT", "200ms")
    setup = Runner([scheduled_agent()], db=sessions.begin)
    for number in range(2):
        submit(setup, installation, f"글 {number}")
    locked, free = setup.run_pending(installation)
    with sessions.begin() as session:
        if job == "expire_approvals":
            make_old(session, locked)
            make_old(session, free)
        else:
            session.execute(
                update(Run).values(
                    status=S.EXECUTING, updated_at=func.now() - timedelta(minutes=11)
                )
            )

    own = sessions.kw["bind"]
    with own.connect() as holder, own.connect() as worker:
        # lock_timeout이 안 걸리면 시험이 멈추지 않고 실패하게 잠금을 풀어 준다
        holder.execute(text("set idle_in_transaction_session_timeout = '10s'"))
        holder.execute(
            text("select 1 from runs where id = :id for update"), {"id": locked}
        )
        before = worker.scalar(text("show lock_timeout"))
        worker.commit()
        # 모든 트랜잭션이 같은 연결을 쓰게 한다
        runner = Runner([], db=sessionmaker(worker, expire_on_commit=False).begin)

        assert getattr(runner, job)() == [free]
        assert worker.scalar(text("show lock_timeout")) == before
        holder.rollback()

    assert f"{locked} (OperationalError)" in caplog.text
    with sessions.begin() as session:
        assert (
            store.get_run(session, locked).status != store.get_run(session, free).status
        )
        if job == "expire_approvals":  # 결정 저장도 함께 취소된다
            assert session.get(Approval, locked).decision is None
