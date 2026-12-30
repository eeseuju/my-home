"""제련소 그래프, 승인, 넘기기, 민감정보 보호 시험. 진짜 LLM·외부 API는 부르지 않는다."""

import json
import logging
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import event, func, select, update

from globee.agents.forge import ForgeAgent, ForgeConfig
from globee.agents.forge.models import ForgeReport, ForgeSubmission
from globee.agents.forge.rules import HELP_MESSAGE
from globee.agents.forge.store import ANSWER_WAIT, RAW_HOURS, SEOUL, STAY, purge
from globee.bot.desk import Desk
from globee.core.contract import Action, Handoff, HandoffTarget, PlatformContext
from globee.core.errors import HandoffRefused, HandoffUnknown, InvalidInput
from globee.core.models import (
    AffinityEvent,
    AgentInstallation,
    Approval,
    Audit,
    BotPrompt,
    MessagePost,
    Outbox,
    Run,
    Workspace,
)
from globee.core.runner import Runner
from globee.core.states import RunStatus

RAW_MARKER = "비밀표식문장_XYZ987"
REPORT_MARKER = "정리표식_ABC123"
TEXT = f"어제 {RAW_MARKER} 발표 자료를 못 만들었어. 날씨가 흐려서 그랬어."


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv("FORGE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("FORGE_HMAC_KEY", "k" * 32)


@pytest.fixture
def db(session):
    @contextmanager
    def nested():
        with session.begin_nested():
            yield session

    return nested


def answer(**changes) -> dict:
    return {
        "risk": "none",
        "checked": [],
        "labels": [{"no": 1, "kind": "fact"}, {"no": 2, "kind": "excuse"}],
        "keep": [REPORT_MARKER],
        "problem": ["발표 준비가 밀림"],
        "try_next": ["미리 초안 잡기"],
        "candidates": [{"steps": ["목차 세 줄 적기"]}],
        "quip": "날씨는 죄가 없어요",
        "other_globe": 0,
        **changes,
    }


class FakeLLM:
    def __init__(self, result=None):
        self.result = result or answer()
        self.calls: list[tuple[str, str]] = []

    def __call__(self):
        return self

    def extract(self, instructions, user_text, schema, *, check=None):
        self.calls.append((instructions, user_text))
        parsed = schema.model_validate(self.result)
        if check and (reason := check(parsed)):
            raise AssertionError(f"unexpected check failure: {reason}")
        return parsed


class FakeTool:
    def __init__(self, name: str, busy_slots=None):
        self.name = name
        self.created: list[tuple[dict, str]] = []
        self.deleted: list[str] = []
        self.busy_slots = busy_slots or []

    def __call__(self):
        return self

    def busy(self, start, end):
        return list(self.busy_slots)

    def _do(self, data: dict, marker: str) -> str:
        ext_id = f"{self.name}-{len(self.created) + 1}"
        self.created.append((data, marker))
        return ext_id

    def _undo(self, external_id: str) -> None:
        self.deleted.append(external_id)

    def _verify(self, external_id: str) -> bool:
        return external_id not in self.deleted

    def _action(self) -> Action:
        return Action(
            name=self.name,
            do=self._do,
            undo=self._undo,
            verify=self._verify,
            find_existing=lambda marker: None,
        )

    def create_task_action(self) -> Action:
        return self._action()

    def create_event_action(self) -> Action:
        return self._action()

    def post_message_action(self) -> Action:
        return self._action()


def make_runner(db, llm=None, todoist=None, calendar=None, discord=None):
    llm = llm or FakeLLM()
    todoist = todoist or FakeTool("todo.create_task")
    calendar = calendar or FakeTool("calendar.create_event")
    discord = discord or FakeTool("discord.post_message")
    agent = ForgeAgent(
        todoist=todoist, calendar=calendar, discord=discord, llm=llm, db=db
    )
    saver = InMemorySaver()
    runner = Runner([agent], db=db, checkpointer=saver)
    return (
        runner,
        agent,
        saver,
        SimpleNamespace(llm=llm, todoist=todoist, calendar=calendar, discord=discord),
    )


def test_deleted_report_only_drops_the_quip(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    session.query(ForgeReport).delete()

    assert runner.decide(run.id, approved=True, by="owner") == RunStatus.SUCCEEDED
    content = tools.discord.created[0][0]["content"]
    assert content.startswith("🧾") and "\n" not in content


def test_submit_approve_execute_and_no_leak(session, db, install, caplog):
    caplog.set_level(logging.DEBUG)
    runner, agent, saver, tools = make_runner(db)
    inst_id = install(agent="forge")

    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert run.status == RunStatus.WAITING_APPROVAL
    # 승인 전에는 외부 쓰기가 전혀 없어야 한다
    assert not tools.todoist.created
    assert not tools.calendar.created
    assert not tools.discord.created

    card = runner.card(run.id)
    assert "고지서" in card["title"]
    assert RAW_MARKER not in json.dumps(card, ensure_ascii=False)
    assert REPORT_MARKER not in json.dumps(card, ensure_ascii=False)

    status = runner.decide(run.id, approved=True, by="owner")
    assert status == RunStatus.SUCCEEDED
    assert len(tools.todoist.created) == 1
    assert not tools.calendar.created  # 캘린더는 빈 시간을 읽기만 한다
    assert tools.todoist.created[0][0]["due"]
    assert len(tools.discord.created) == 1
    discord_msg = tools.discord.created[0][0]["content"]
    assert "10분 ×" in discord_msg
    assert "목차 세 줄 적기" not in discord_msg

    # 원문·정리 표식이 그래프 상태, 공통 테이블, 알림, 로그 어디에도 없어야 한다
    saved_state = saver.get_tuple({"configurable": {"thread_id": f"forge:{run.id}"}})
    state_dump = json.dumps(saved_state.checkpoint, default=str, ensure_ascii=False)
    audit_dump = json.dumps(
        [
            {"event": a.event, "detail": a.detail}
            for a in session.scalars(select(Audit)).all()
        ],
        default=str,
        ensure_ascii=False,
    )
    notice_dump = json.dumps(
        [n.payload for n in session.scalars(select(Outbox)).all()],
        default=str,
        ensure_ascii=False,
    )
    approval_dump = json.dumps(
        [
            {"choice": a.choice, "reason": a.reason}
            for a in session.scalars(select(Approval)).all()
        ],
        ensure_ascii=False,
    )
    post_dump = json.dumps(
        [
            {"marker": p.marker, "status": p.status}
            for p in session.scalars(select(MessagePost)).all()
        ],
        ensure_ascii=False,
    )
    run_dump = json.dumps(
        [
            {"errors": r.errors, "external_ids": r.external_ids}
            for r in session.scalars(select(Run)).all()
        ],
        default=str,
        ensure_ascii=False,
    )
    ctx = PlatformContext(
        workspace_id="", installation_id=str(inst_id), config=ForgeConfig()
    )
    records_dump = json.dumps(
        [asdict(r) for r in agent.records(ctx)],
        default=str,
        ensure_ascii=False,
    )
    for where, text in [
        ("checkpoint", state_dump),
        ("audit", audit_dump),
        ("outbox", notice_dump),
        ("approvals", approval_dump),
        ("message_posts", post_dump),
        ("runs", run_dump),
        ("records", records_dump),
        ("calendar", json.dumps(tools.calendar.created, ensure_ascii=False)),
        ("discord", discord_msg),
        ("logs", caplog.text),
    ]:
        assert RAW_MARKER not in text, f"{where}에 원문 표식이 남음"
        assert REPORT_MARKER not in text, f"{where}에 정리 표식이 남음"


def test_reject_makes_no_external_writes(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert run.status == RunStatus.WAITING_APPROVAL
    assert runner.decide(run.id, approved=False, by="owner") == RunStatus.REJECTED
    assert not tools.todoist.created
    assert not tools.calendar.created
    assert not tools.discord.created


def test_neutral_todo_title_mode(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")
    runner.configure(inst_id, {"todo_title_mode": "neutral"})
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert runner.decide(run.id, approved=True, by="owner") == RunStatus.SUCCEEDED
    assert tools.todoist.created[0][0]["title"] == "제련 1/1"


def test_risky_text_rejected_at_accept_without_run(session, db, install):
    runner, _, _, tools = make_runner(db)
    inst_id = install(agent="forge")
    with pytest.raises(InvalidInput) as error:
        runner.submit(inst_id, {"text": "죽고 싶어"})
    assert str(error.value) == HELP_MESSAGE
    assert session.scalar(select(func.count()).select_from(Run)) == 0
    assert session.scalar(select(func.count()).select_from(ForgeSubmission)) == 0
    assert not tools.llm.calls


def test_llm_risk_possible_skips_silently(session, db, install):
    llm = FakeLLM(answer(risk="possible", labels=[]))
    runner, agent, _, tools = make_runner(db, llm=llm)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert run.status == RunStatus.SKIPPED
    assert not tools.todoist.created
    assert session.scalar(select(func.count()).select_from(Outbox)) == 0

    report = session.scalars(select(ForgeReport)).one()
    ctx = PlatformContext(
        workspace_id="", installation_id=str(inst_id), config=ForgeConfig()
    )
    detail = agent.view(ctx, {"report_id": str(report.id)})
    assert detail["safety_stop"] is True
    assert detail["message"] == HELP_MESSAGE


def test_no_candidates_skips_silently(session, db, install):
    runner, _, _, tools = make_runner(db, llm=FakeLLM(answer(candidates=[])))
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert run.status == RunStatus.SKIPPED
    assert not tools.todoist.created


def test_no_free_slot_skips(session, db, install):
    now = datetime.now(SEOUL)
    busy = [(now - timedelta(days=1), now + timedelta(days=3))]
    runner, _, _, tools = make_runner(
        db, calendar=FakeTool("calendar.create_event", busy_slots=busy)
    )
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    assert run.status == RunStatus.SKIPPED
    assert not tools.todoist.created


def test_handoff_flow_and_edge_cases(session, db, install):
    target_a = HandoffTarget(id="00000000-0000-0000-0000-000000000001", name="업무")
    target_b = HandoffTarget(id="00000000-0000-0000-0000-000000000002", name="업무")
    agent = ForgeAgent(
        todoist=FakeTool("todo.create_task"),
        calendar=FakeTool("calendar.create_event"),
        discord=FakeTool("discord.post_message"),
        llm=FakeLLM(answer(other_globe=1)),
        db=db,
    )
    inst_id = install(agent="forge")
    # target UUID must exist in workspaces for FK move_target
    for t in (target_a, target_b):
        session.add(Workspace(id=UUID(t.id), owner_user_id="owner", name=t.name))
    session.flush()

    handed: list[tuple[str, dict]] = []
    outcome: dict[str, Exception | Handoff] = {
        "result": Handoff(accepted_id="new-1", run_failed=False)
    }

    def fake_handoff(target_id: str, payload: dict) -> Handoff:
        handed.append((target_id, payload))
        result = outcome["result"]
        if isinstance(result, Exception):
            raise result
        return result

    ctx = PlatformContext(
        workspace_id="",
        installation_id=str(inst_id),
        config=ForgeConfig(),
        handoff_targets=lambda: [target_a, target_b],
        handoff=fake_handoff,
    )
    sub_id = agent.accept(ctx, {"text": TEXT})
    from globee.agents.forge.store import extract

    extract(str(inst_id), sub_id, agent.llm, db, ctx.handoff_targets)
    qs = agent.questions(ctx)
    assert len(qs) == 1
    assert "업무 (0000)" in qs[0].options
    assert STAY in qs[0].options

    # 1) HandoffRefused -> asked로 돌아가고 대상 비워짐
    outcome["result"] = HandoffRefused("거절됨")
    with pytest.raises(HandoffRefused):
        agent.accept(ctx, {"question": qs[0].id, "answer": "업무 (0000)"})
    report = session.scalars(select(ForgeReport)).one()
    session.refresh(report)
    assert report.move_state == "asked"
    assert report.move_target is None

    # 2) HandoffUnknown -> 바로 다시 물을 수 있고 "이미 넘어갔을 수 있어요" 안내
    qs = agent.questions(ctx)
    outcome["result"] = HandoffUnknown("시간 초과")
    with pytest.raises(InvalidInput) as err:
        agent.accept(ctx, {"question": qs[0].id, "answer": "업무 (0000)"})
    assert "이미 넘어갔을 수 있어요" in str(err.value)
    qs = agent.questions(ctx)
    assert len(qs) == 1
    assert "이미 넘어갔을 수 있어요" in qs[0].title
    assert list(qs[0].options) == ["업무 (0000)", STAY]

    # 3) 성공 -> 원문/본문 지우고 moved, delete_after=None, purge에서 남음
    outcome["result"] = Handoff(accepted_id="new-2", run_failed=False)
    agent.accept(ctx, {"question": qs[0].id, "answer": "업무 (0000)"})
    session.refresh(report)
    assert report.move_state == "moved"
    assert report.body_enc is None
    assert report.delete_after is None
    purge(str(inst_id), db)
    assert session.scalar(select(func.count()).select_from(ForgeReport)) == 1


def test_short_text_does_not_propose_handoff(session, db, install):
    target_id = UUID("00000000-0000-0000-0000-000000000010")
    session.add(Workspace(id=target_id, owner_user_id="owner", name="개인"))
    session.flush()
    inst_id = install(agent="forge")
    llm = FakeLLM(
        answer(
            labels=[
                {"no": 1, "kind": "fact"},
                {"no": 2, "kind": "fact"},
                {"no": 3, "kind": "fact"},
            ],
            other_globe=1,
        )
    )
    from globee.agents.forge.store import accept, extract

    ctx = PlatformContext(
        workspace_id="",
        installation_id=str(inst_id),
        config=ForgeConfig(),
        handoff_targets=lambda: [HandoffTarget(id=str(target_id), name="개인")],
    )
    # 10자 이상이지만 문장부호를 뺀 _joined는 10자 미만
    short_raw = "짧아! 진짜야! 봐!"
    sub_id = accept(ctx, {"text": short_raw}, db)
    extract(str(inst_id), sub_id, llm, db, ctx.handoff_targets)
    report = session.scalars(select(ForgeReport)).one()
    assert report.move_state is None


def test_view_filters_and_errors(session, db, install):
    runner, agent, _, _ = make_runner(db)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    report = session.scalars(select(ForgeReport)).one()
    ctx = PlatformContext(
        workspace_id="", installation_id=str(inst_id), config=ForgeConfig()
    )
    listing = agent.view(ctx, {})
    assert len(listing["reports"]) == 1
    assert "notice" in listing
    detail = agent.view(ctx, {"report_id": str(report.id)})
    assert detail["quip"] == "날씨는 죄가 없어요"
    ctx_no_humor = PlatformContext(
        workspace_id="",
        installation_id=str(inst_id),
        config=ForgeConfig(humor="off"),
    )
    assert agent.view(ctx_no_humor, {"report_id": str(report.id)})["quip"] == ""
    with pytest.raises(InvalidInput):
        agent.view(ctx, {"report_id": "bad-id"})
    with pytest.raises(InvalidInput):
        agent.view(ctx, {"kept": "maybe"})


def test_schedule_is_hourly_and_purges_at_23_hours(session, db, install):
    agent = ForgeAgent(
        todoist=FakeTool("todo.create_task"),
        calendar=FakeTool("calendar.create_event"),
        discord=FakeTool("discord.post_message"),
        llm=FakeLLM(),
        db=db,
    )
    assert agent.schedule == "0 * * * *"
    inst_id = install(agent="forge")
    ctx = PlatformContext(
        workspace_id="", installation_id=str(inst_id), config=ForgeConfig()
    )
    sub_id = agent.accept(ctx, {"text": TEXT})
    session.execute(
        update(ForgeSubmission)
        .filter_by(id=UUID(sub_id))
        .values(created_at=func.now() - timedelta(hours=RAW_HOURS, minutes=5))
    )
    agent.collect(ctx)
    row = session.get(ForgeSubmission, UUID(sub_id), populate_existing=True)
    assert row.raw_text_enc is None


def test_expired_question_can_be_reopened_by_resubmitting(session, db, install):
    target_id = UUID("00000000-0000-0000-0000-000000000020")
    session.add(Workspace(id=target_id, owner_user_id="owner", name="업무"))
    session.flush()
    inst_id = install(agent="forge")
    agent = ForgeAgent(
        todoist=FakeTool("todo.create_task"),
        calendar=FakeTool("calendar.create_event"),
        discord=FakeTool("discord.post_message"),
        llm=FakeLLM(answer(other_globe=1)),
        db=db,
    )
    ctx = PlatformContext(
        workspace_id="",
        installation_id=str(inst_id),
        config=ForgeConfig(),
        handoff_targets=lambda: [HandoffTarget(id=str(target_id), name="업무")],
    )
    sub_id = agent.accept(ctx, {"text": TEXT})
    from globee.agents.forge.store import extract, pending

    sub = session.get(ForgeSubmission, UUID(sub_id))
    session.add(
        Run(
            installation_id=inst_id,
            business_key=sub.input_key,
            attempt=1,
            status=RunStatus.SKIPPED,
        )
    )
    session.flush()
    extract(str(inst_id), sub_id, agent.llm, db, ctx.handoff_targets)
    session.execute(
        update(ForgeReport).values(
            move_at=datetime.now(SEOUL) - ANSWER_WAIT - timedelta(minutes=1)
        )
    )
    purge(str(inst_id), db)
    report = session.scalars(select(ForgeReport)).one()
    session.refresh(report)
    assert report.move_state == "stayed"
    assert pending(str(inst_id), db) == []

    # 같은 글을 다시 내면 attempt가 올라가 다시 처리 대상이 된다
    assert agent.accept(ctx, {"text": TEXT}) == sub_id
    items = pending(str(inst_id), db)
    assert len(items) == 1
    assert items[0]["attempt"] == 2


def test_moved_text_resubmission_raises_invalid_input(session, db, install):
    target_id = UUID("00000000-0000-0000-0000-000000000030")
    session.add(Workspace(id=target_id, owner_user_id="owner", name="업무"))
    session.flush()
    inst_id = install(agent="forge")
    agent = ForgeAgent(
        todoist=FakeTool("todo.create_task"),
        calendar=FakeTool("calendar.create_event"),
        discord=FakeTool("discord.post_message"),
        llm=FakeLLM(answer(other_globe=1)),
        db=db,
    )
    ctx = PlatformContext(
        workspace_id="",
        installation_id=str(inst_id),
        config=ForgeConfig(),
        handoff_targets=lambda: [HandoffTarget(id=str(target_id), name="업무")],
        handoff=lambda tid, payload: Handoff(accepted_id="x", run_failed=False),
    )
    sub_id = agent.accept(ctx, {"text": TEXT})
    from globee.agents.forge.store import extract

    extract(str(inst_id), sub_id, agent.llm, db, ctx.handoff_targets)
    qs = agent.questions(ctx)
    agent.accept(ctx, {"question": qs[0].id, "answer": "업무"})

    with pytest.raises(InvalidInput) as error:
        agent.accept(ctx, {"text": TEXT})
    assert "이미 다른 방으로 넘긴 글이에요" in str(error.value)


def test_handoff_question_reaches_web_and_bot(session, db, install):
    """실행기를 거쳐도 질문이 나와야 웹과 봇에서 답할 수 있다."""
    inst_id = install(agent="forge")
    mine = session.get(AgentInstallation, inst_id).workspace_id
    owner = session.get(Workspace, mine).owner_user_id
    session.add(Workspace(id=UUID(int=40), owner_user_id=owner, name="업무"))
    session.flush()
    runner, _, _, _ = make_runner(db, llm=FakeLLM(answer(other_globe=1)))
    # 넘길 곳은 같은 주인의, 제련소가 설치된 다른 글로브다
    session.add(AgentInstallation(workspace_id=UUID(int=40), agent="forge"))
    session.flush()
    runner.submit(inst_id, {"text": TEXT})
    [question] = runner.questions(inst_id)
    assert STAY in question.options
    globe = session.get(AgentInstallation, inst_id).workspace_id
    [asked] = Desk(runner, globe, db=db).pending()
    shown = json.dumps(asdict(asked), ensure_ascii=False, default=str)
    assert RAW_MARKER not in shown and REPORT_MARKER not in shown


def test_bot_card_hides_titles_and_diary(session, db, install):
    """채팅방 카드와 bot_prompts에는 할 일 제목, 일기 글, 핑계 비중이 없다."""
    runner, _, _, _ = make_runner(db)
    inst_id = install(agent="forge")
    desk = Desk(runner, session.get(AgentInstallation, inst_id).workspace_id, db=db)
    runner.submit(inst_id, {"text": TEXT})

    [card] = desk.pending()
    assert "할 일 1개 (제목은 웹에서 확인)" in "\n".join(card.lines)
    [run_id] = session.scalars(select(Run.id).filter_by(installation_id=inst_id))
    web = json.dumps(runner.card(run_id), ensure_ascii=False)
    assert "목차 세 줄 적기" in web and "핑계 비중" in web  # 웹은 그대로다

    assert desk.answer(card.id, 0, "discord:1").startswith("✨")
    desk.pending()  # 결과 글도 bot_prompts에 적힌다
    saved = json.dumps(
        list(session.scalars(select(BotPrompt.payload))), ensure_ascii=False
    )
    for private in ("목차 세 줄 적기", "핑계 비중", RAW_MARKER, REPORT_MARKER):
        assert private not in saved


def diary_globe(session, db, install):
    runner, agent, saver, tools = make_runner(db)
    inst_id = install(agent="forge")
    workspace = session.get_one(AgentInstallation, inst_id).workspace_id
    return Desk(runner, workspace, db=db), runner, inst_id


def test_diary_command_leaves_no_text_in_the_channel(session, db, install, caplog):
    caplog.set_level(logging.DEBUG)
    desk, runner, inst_id = diary_globe(session, db, install)

    said = [desk.write("forge", TEXT)]
    [card] = desk.pending()
    desk.mark_posted(card.id)
    said.append(desk.answer(card.id, 0, "discord:1"))
    posted = [card, *desk.pending()]

    shown = json.dumps(
        [said, [asdict(p) for p in posted]], default=str, ensure_ascii=False
    )
    shown += json.dumps(
        [row.payload for row in session.scalars(select(BotPrompt))],
        ensure_ascii=False,
    )
    assert "고지서" in shown and len(posted) == 2
    for secret in (RAW_MARKER, REPORT_MARKER, "목차 세 줄 적기"):
        assert secret not in shown and secret not in caplog.text


def test_turned_off_forge_still_deletes_old_text(session, db, install):
    desk, runner, inst_id = diary_globe(session, db, install)
    runner.submit(inst_id, {"text": TEXT})
    runner.configure(inst_id, {}, False)
    session.execute(
        update(ForgeSubmission).values(
            created_at=func.now() - timedelta(hours=RAW_HOURS + 1),
            raw_text_enc=b"old",
        )
    )
    before = session.query(Run).count()

    runner.run_scheduled("forge")

    assert session.scalar(select(ForgeSubmission.raw_text_enc)) is None
    assert session.query(Run).count() == before  # 지우기만 하고 실행하지 않는다


def test_affinity_once_per_submission_and_never_drops(session, db, install):
    runner, agent, saver, tools = make_runner(db)
    inst_id = install(agent="forge")

    runner.submit(inst_id, {"text": TEXT})
    runner.submit(inst_id, {"text": f"{TEXT} 또 적었어."})
    runner.submit(inst_id, {"text": TEXT})  # 같은 접수는 다시 안 오른다

    events = session.query(AffinityEvent).filter_by(reason="write").all()
    assert len(events) == 2
    assert not any(RAW_MARKER in event.dedup_key for event in events)
    for config in (
        agent.config_model(),
        agent.config_model(affinity_first_loss=5, affinity_second_loss=10),  # 켜도 0
    ):
        assert (config.affinity_first_loss, config.affinity_second_loss) == (0, 0)


@pytest.mark.parametrize("mode", ["action", "neutral"])
def test_rejected_bill_stays_viewable_and_encrypted(session, db, install, mode):
    runner, _, saver, _ = make_runner(db)
    inst_id = install(agent="forge")
    runner.configure(inst_id, {"todo_title_mode": mode})
    runner.submit(inst_id, {"text": TEXT})
    run = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    titles = [
        line.removeprefix("할 일: ").rsplit(" (", 1)[0]
        for line in runner.card(run.id)["planned"]
        if line.startswith("할 일: ")
    ]
    runner.decide(run.id, False, "user-1")

    report = session.scalars(select(ForgeReport)).one()
    found = runner.view(inst_id, {"report_id": str(report.id)})

    assert found["run_status"] == "REJECTED"
    assert found["bill"] == {"titles": titles, "blocks": len(titles)}
    assert titles == (["제련 1/1"] if mode == "neutral" else ["목차 세 줄 적기"])
    assert "목차".encode() not in report.body_enc
    state = str(list(saver.list({"configurable": {"thread_id": f"forge:{run.id}"}})))
    assert RAW_MARKER not in state and REPORT_MARKER not in state
    assert "'bill'" not in state


def test_view_list_has_run_status_in_one_query(session, db, install):
    runner, _, _, _ = make_runner(db)
    inst_id = install(agent="forge")
    runner.submit(inst_id, {"text": TEXT})
    first = session.scalars(select(Run).filter_by(installation_id=inst_id)).one()
    runner.decide(first.id, False, "user-1")
    runner.submit(inst_id, {"text": TEXT.replace("어제", "그제")})

    queries = []

    def count(conn, cursor, statement, *args):
        if "forge_reports" in statement:
            queries.append(statement)

    event.listen(session.get_bind(), "before_cursor_execute", count)
    listing = runner.view(inst_id, {})
    event.remove(session.get_bind(), "before_cursor_execute", count)

    assert [r["run_status"] for r in listing["reports"]].count("REJECTED") == 1
    assert {r["run_status"] for r in listing["reports"]} == {
        "REJECTED",
        "WAITING_APPROVAL",
    }
    assert len(queries) == 1
