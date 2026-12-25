"""판단할 때 하는 조회가 실행별로 도구마다 한 줄(lookup)씩 남는지."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import copy_context
from typing import TypedDict
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import create_engine, make_url, select, text
from sqlalchemy.orm import sessionmaker

from globee.agents.fake import FakeAgent
from globee.core import retry, store
from globee.core.db import migrate
from globee.core.errors import RejectedError, RetryableError
from globee.core.models import AgentInstallation, Audit, Workspace
from globee.core.retry import retry_read
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from globee.core.toolcalls import collect_calls, summaries, tracked

SECRET = "비밀 원문"


@tracked("test.read")
def read(value, fail=False):
    if fail:
        raise RuntimeError(SECRET)
    return value


class Reading(FakeAgent):
    """승인 전(plan)과 후(execute)에 조회하는 에이전트."""

    def __init__(self):
        super().__init__()
        self.before = lambda state: read(SECRET)
        self.after = lambda state: read(SECRET)

    def build_graph(self, ctx):
        graph = super().build_graph(ctx)
        for name, extra in (("plan", "before"), ("execute", "after")):
            node = graph.nodes[name].runnable
            original = node.func

            def run(state, original=original, extra=extra):
                getattr(self, extra)(state)
                return original(state)

            node.func = run
        return graph


@pytest.fixture
def agent():
    return Reading()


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


def lookups(session, run_id):
    rows = session.scalars(
        select(Audit.detail)
        .where(Audit.run_id == run_id, Audit.event == "lookup")
        .order_by(Audit.id)
    )
    return list(rows)


def counts(rows):
    return [(row["tool"], row["calls"], row["failed"]) for row in rows]


def test_before_and_after_approval_are_separate(session, runner, agent, start):
    agent.before = lambda state: [read(1), read(2)]
    run_id = start()
    assert counts(lookups(session, run_id)) == [("test.read", 2, 0)]

    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
    assert counts(lookups(session, run_id)) == [
        ("test.read", 2, 0),
        ("test.read", 1, 0),
    ]
    other = start()  # 앞 실행의 숫자가 넘어오지 않는다
    assert counts(lookups(session, other)) == [("test.read", 2, 0)]


@pytest.mark.parametrize("when", ["before", "after"])
def test_saved_even_when_the_graph_fails(session, runner, agent, start, when):
    setattr(agent, when, lambda state: [read(1), read(SECRET, fail=True)])
    run_id = start()
    status = S.FAILED
    if when == "after":  # 승인 뒤의 알 수 없는 오류는 사람이 확인한다
        status = S.MANUAL_REQUIRED
        assert runner.decide(run_id, approved=True, by="user-1") == status

    run = store.get_run(session, run_id)
    assert (run.status, run.errors) == (status, ["RuntimeError"])
    row = lookups(session, run_id)[-1]
    assert (row["result"], row["calls"], row["failed"]) == ("error", 2, 1)
    assert row["errors"] == {"RuntimeError": 1}


@pytest.mark.parametrize("fail", [False, True])
def test_save_failure_changes_nothing(monkeypatch, session, runner, agent, start, fail):
    real = store.record_tool

    def broken(session, run_id, detail, event="tool"):
        if event == "lookup":
            raise OSError
        real(session, run_id, detail, event)

    monkeypatch.setattr(store, "record_tool", broken)
    agent.after = lambda state: read(1, fail=fail)
    run_id = start()

    status = runner.decide(run_id, approved=True, by="user-1")
    assert status == (S.MANUAL_REQUIRED if fail else S.SUCCEEDED)
    assert len(agent.external) == (0 if fail else 1)
    assert lookups(session, run_id) == []


def test_only_names_and_numbers_are_saved(session, agent, start):
    def swallowed(state):
        read(SECRET)
        with pytest.raises(RuntimeError):
            read(SECRET, fail=True)

    agent.before = swallowed
    [row] = lookups(session, start())

    assert set(row) == {
        "tool",
        "result",
        "calls",
        "failed",
        "retries",
        "read_retries",
        "ms",
        "errors",
    }
    assert SECRET not in str(row)


def test_parallel_nodes_lose_no_count():
    class State(TypedDict, total=False):
        x: int

    def node(state):
        for _ in range(500):
            read(1)
        return {}

    graph = StateGraph(State)
    for number in range(8):
        graph.add_node(f"n{number}", node)
        graph.add_edge(START, f"n{number}")
        graph.add_edge(f"n{number}", END)

    with collect_calls() as box:
        graph.compile().invoke({"x": 1})
    rows = summaries(box)  # 노드마다 한 줄
    assert sorted((row["node"], row["calls"]) for row in rows) == [
        (f"n{number}", 500) for number in range(8)
    ]


def test_parallel_threads_share_one_box():
    with collect_calls() as box, ThreadPoolExecutor(8) as pool:
        jobs = [
            pool.submit(copy_context().run, lambda: [read(1) for _ in range(500)])
            for _ in range(8)
        ]
        [job.result() for job in jobs]
    assert counts(summaries(box)) == [("test.read", 4000, 0)]


def test_outside_a_run_nothing_is_counted(session, runner, agent, install):
    assert read("값") == "값"
    with pytest.raises(RuntimeError):
        read(1, fail=True)

    agent.questions = lambda ctx: read([])
    assert runner.questions(install()) == []
    with collect_calls() as box:
        pass
    assert box == {}
    assert session.scalars(select(Audit).where(Audit.event == "lookup")).all() == []


@pytest.fixture
def db():
    """동시에 도는 실행은 연결이 따로여야 해서 임시 공간에 진짜로 저장한다."""
    url = make_url(os.environ.get("DATABASE_URL") or "postgresql://")
    if url.host not in ("localhost", "127.0.0.1"):
        pytest.skip("진짜로 저장하는 시험은 내 컴퓨터의 DB와 CI에서만 한다")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"test_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f"create schema {schema}"))
    here = create_engine(url.update_query_dict({"options": f"-csearch_path={schema}"}))
    with here.begin() as conn:
        migrate(conn)
    yield sessionmaker(here, expire_on_commit=False).begin
    here.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"drop schema {schema} cascade"))
    admin.dispose()


def test_two_runs_at_once_do_not_mix(db, agent):
    with db() as session:
        globes = [Workspace(owner_user_id="user-1", name=n) for n in ("a", "b")]
        session.add_all(globes)
        session.flush()
        rows = [AgentInstallation(workspace_id=g.id, agent="fake") for g in globes]
        session.add_all(rows)
        session.flush()
        first, second = (row.id for row in rows)
    both = threading.Barrier(2, timeout=10)

    def before(state):
        times = 3 if state["item"]["text"] == "셋" else 7
        both.wait()  # 두 실행이 함께 도는 중에 센다
        for _ in range(times):
            read(1)
        both.wait()

    agent.before = before
    runner = Runner([agent], db=db)

    def run(installation, message):
        runner.submit(installation, {"text": message})

    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(run, first, "셋"), pool.submit(run, second, "일곱")]
        [job.result() for job in jobs]

    with db() as session:
        saved = session.scalars(select(Audit.detail).where(Audit.event == "lookup"))
        assert sorted(row["calls"] for row in saved) == [3, 7]


def nodes(session, run_id, event):
    return session.execute(
        select(Audit.node, Audit.detail, Audit.to_status)
        .where(Audit.run_id == run_id, Audit.event == event)
        .order_by(Audit.id)
    ).all()


def test_node_name_is_recorded_only_inside_nodes(session, runner, agent, start):
    run_id = start()
    runner.decide(run_id, approved=True, by="user-1")

    assert [row.node for row in nodes(session, run_id, "lookup")] == [
        "plan",
        "execute",
    ]
    assert {row.node for row in nodes(session, run_id, "tool")} == {"execute"}
    assert all("node" not in row.detail for row in nodes(session, run_id, "tool"))
    status = {row.to_status: row.node for row in nodes(session, run_id, "status")}
    assert status.pop(S.WAITING_APPROVAL) == "approval"
    assert set(status.values()) == {None}


def flaky(failures):
    """failures번 실패한 뒤 성공하는 조회."""
    left = [failures]

    @tracked("test.flaky")
    def call():
        def once():
            if left[0]:
                left[0] -= 1
                raise RetryableError(SECRET)
            return "ok"

        return retry_read(once)

    return call


@pytest.mark.parametrize(("failures", "retries"), [(0, 0), (2, 2), (9, 2)])
def test_retries_are_counted(
    monkeypatch, session, runner, agent, start, failures, retries
):
    monkeypatch.setattr(retry, "WAITS", (0, 0))
    agent.before = lambda state: flaky(failures)()
    run_id = start()
    [row] = nodes(session, run_id, "lookup")
    assert (row.detail["retries"], row.detail["read_retries"]) == (0, retries)
    assert row.detail["failed"] == (failures > 2)


def test_reads_inside_an_action_are_not_resends_or_lookups(
    monkeypatch, session, runner, agent, start
):
    monkeypatch.setattr(retry, "WAITS", (0, 0))
    original = agent.actions

    def actions(ctx):
        made = original(ctx)
        for action in made.values():
            do = action.do

            def retried(data, marker, do=do):
                flaky(2)()  # 읽기를 다시 한 것은 밖에 다시 보낸 것이 아니다
                return do(data, marker)

            action.do = retried
        return made

    agent.actions = actions
    run_id = start()
    runner.decide(run_id, approved=True, by="user-1")
    rows = [row.detail for row in nodes(session, run_id, "tool")]
    assert {
        (row["stage"] == "do", row["retries"], row["read_retries"]) for row in rows
    } == {(True, 0, 2), (False, 0, 0)}
    found = nodes(session, run_id, "lookup")
    assert "test.flaky" not in [row.detail["tool"] for row in found]


def test_node_names_and_retries_of_two_runs_do_not_mix(monkeypatch):
    monkeypatch.setattr(retry, "WAITS", (0, 0))
    together = threading.Barrier(2)

    def run(node, failures):
        def work(state):
            together.wait(5)
            flaky(failures)()
            together.wait(5)
            return {}

        graph = StateGraph(dict)
        graph.add_node(node, work)
        graph.add_edge(START, node)
        graph.add_edge(node, END)
        with collect_calls() as box:
            graph.compile().invoke({})
        return [(row["node"], row["read_retries"]) for row in summaries(box)]

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(run, ["first", "second"], [1, 2])
    assert (first, second) == ([("first", 1)], [("second", 2)])


def reject(state):
    raise RejectedError(SECRET)


@pytest.mark.parametrize(("when", "node"), [("before", "plan"), ("after", "execute")])
def test_failed_status_has_the_failing_node(session, runner, agent, start, when, node):
    setattr(agent, when, reject)
    run_id = start()
    if when == "after":
        assert runner.decide(run_id, approved=True, by="user-1") == S.FAILED

    status = {row.to_status: row.node for row in nodes(session, run_id, "status")}
    assert status[S.FAILED] == node


def test_unknown_failing_node_still_fails_the_run(
    monkeypatch, session, runner, agent, start
):
    def broken(self, *args, **kwargs):
        raise OSError

    monkeypatch.setattr(CompiledStateGraph, "get_state", broken)
    agent.before = reject
    run_id = start()

    assert store.get_run(session, run_id).status == S.FAILED
    assert nodes(session, run_id, "status")[-1].node is None


def test_approval_opens_even_if_the_checkpoint_cannot_be_read(
    monkeypatch, session, runner, start
):
    def broken(self, *args, **kwargs):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr(CompiledStateGraph, "get_state", broken)
        run_id = start()

    assert store.get_run(session, run_id).status == S.WAITING_APPROVAL
    assert nodes(session, run_id, "status")[-1].node is None
    assert runner.decide(run_id, approved=True, by="user-1") == S.SUCCEEDED
