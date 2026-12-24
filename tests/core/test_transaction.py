"""다른 DB 시험은 끝나면 전부 취소한다. 여기서는 진짜로 저장하고 취소되는지 본다."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import make_url, select, text

from globee.agents.fake import FakeAgent
from globee.core import db, store
from globee.core.models import AgentInstallation, Run, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus as S


def _reconnect():
    db.engine().dispose()
    db.engine.cache_clear()
    db._sessions.cache_clear()


@pytest.fixture
def runner(monkeypatch):
    """임시 공간에 진짜로 저장하는 실행기. 끝나면 그 공간을 지운다."""
    url = make_url(os.environ.get("DATABASE_URL") or "postgresql://")
    if url.host not in ("localhost", "127.0.0.1"):
        pytest.skip("진짜로 저장하는 시험은 내 컴퓨터의 DB와 CI에서만 한다")
    schema = f"test_{uuid4().hex}"
    with db.engine().begin() as conn:
        conn.execute(text(f"create schema {schema}"))

    only_here = url.update_query_dict({"options": f"-csearch_path={schema}"})
    with monkeypatch.context() as patch:
        patch.setenv("DATABASE_URL", only_here.render_as_string(hide_password=False))
        _reconnect()
        with db.engine().begin() as conn:
            db.migrate(conn)
        yield Runner([FakeAgent()])
        _reconnect()

    with db.engine().begin() as conn:
        conn.execute(text(f"drop schema {schema} cascade"))


def _install():
    with db.transaction() as session:
        globe = Workspace(owner_user_id="user-1", name="my-home")
        session.add(globe)
        session.flush()
        installation = AgentInstallation(workspace_id=globe.id, agent="fake")
        session.add(installation)
    return installation.id


@pytest.fixture
def run_id(runner):
    runner.submit(_install(), {"text": "안녕"})
    with db.transaction() as session:
        return session.scalar(select(Run.id))


def test_result_is_really_saved(runner, run_id):
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    with db.transaction() as session:
        assert store.get_run(session, run_id).status == S.SUCCEEDED


def test_failed_decision_is_undone(monkeypatch, runner, run_id):
    def broken(*args, **kwargs):
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(store, "set_status", broken)
        with pytest.raises(RuntimeError):
            runner.decide(run_id, approved=True, by="user-1")

    # 결정도 함께 취소되어 다시 승인할 수 있다
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED


@pytest.fixture
def start_server(monkeypatch, runner):
    """서버를 (다시) 켜는 함수. 이전 연결은 버리고 새 Runner와 새 saver를 준다."""
    agent = runner.agents["fake"]  # FakeAgent는 접수한 글과 외부를 메모리에 둔다
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    savers = []

    def _stop():
        for saver in savers:
            saver.conn.close()
        savers.clear()
        _reconnect()

    def _start():
        _stop()
        savers.append(db.open_checkpointer())
        return Runner([agent], checkpointer=savers[0])

    # runner의 patch보다 먼저 되돌려야 해서 따로 연다
    with monkeypatch.context() as patch:
        patch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
        _start()
        savers[0].setup()
        yield _start
        _stop()


def test_waiting_run_survives_restart(start_server):
    server = start_server()
    installation = _install()
    for words in ("승인할 일", "거절할 일"):
        server.submit(installation, {"text": words})
    approve_id, reject_id = server.run_pending(installation)

    server = start_server()
    agent = server.agents["fake"]
    assert server.card(approve_id)["title"] == "연습 승인"
    assert agent.external == {}
    assert server.decide(approve_id, approved=True, by="user-1") == S.SUCCEEDED
    assert server.decide(reject_id, approved=False, by="user-1") == S.REJECTED
    [note] = agent.external.values()
    assert note["marker"] == str(approve_id)


def test_error_text_is_not_saved(monkeypatch, start_server):
    server = start_server()
    installation = _install()
    server.submit(installation, {"text": "안녕"})
    [run_id] = server.run_pending(installation)

    def broken(ctx):
        raise ValueError("SECRET-TEXT")

    monkeypatch.setattr(server.agents["fake"], "actions", broken)
    server.decide(run_id, approved=True, by="user-1")

    with db.engine().connect() as conn:
        query = "select blob from checkpoint_writes where channel = '__error__'"
        [blob] = conn.scalars(text(query))
    assert b"ValueError" in blob
    assert b"SECRET-TEXT" not in blob
