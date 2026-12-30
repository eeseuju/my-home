"""교안의 T1~T8. 일정 요청 -> 승인 -> 캘린더 변경 -> Discord 카드 흐름으로 확인한다.

여기서는 외부 도구가 모두 가짜다. 실제 서비스 증빙은 docs/test-plan.md의 순서로 따로 남긴다.
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import RejectedError, ResultUnknownError
from globee.core.models import AgentInstallation, Approval, Audit, Run
from globee.core.states import RunStatus as S


def send(world, request):
    """요청을 보내고, 그 때문에 새로 생긴 실행을 돌려준다."""
    before = set(world.session.scalars(select(Run.id)))
    world.runner.submit(world.ids["calendar"], request)
    return [i for i in world.session.scalars(select(Run.id)) if i not in before]


@pytest.fixture
def ask(world):
    start = (world.clock + timedelta(days=3)).replace(hour=19)
    world.calendar.add("meet", "민지 만나기", start)

    def _ask(key="one"):
        request = {
            "kind": "update",
            "source": "organizer",
            "request_key": key,
            "event_id": "meet",
            "title": "민지 만나기 · 파스타",
        }
        return send(world, request)

    return _ask


def title(world):
    return world.calendar.items["meet"].title


def status(world, run_id):
    world.session.expire_all()
    return world.session.get(Run, run_id).status


def approve(world, run_id, approved=True):
    return world.runner.decide(run_id, approved, by="discord:1")


def test_t1_approved(world, ask):
    [run] = ask()
    assert status(world, run) == S.WAITING_APPROVAL
    assert (title(world), world.discord.posts) == ("민지 만나기", {})
    assert approve(world, run) == S.SUCCEEDED
    assert title(world) == "민지 만나기 · 파스타"
    assert len(world.discord.posts) == 1


def test_t2_rejected(world, ask):
    [run] = ask()
    assert approve(world, run, False) == S.REJECTED
    assert (title(world), world.discord.posts) == ("민지 만나기", {})


@pytest.mark.parametrize(
    "answer",
    [
        RejectedError,
        {
            "is_event": False,
            "title": "",
            "date": None,
            "start_time": None,
            "minutes": 60,
        },
        {
            "is_event": True,
            "title": "x",
            "date": "내일",
            "start_time": None,
            "minutes": 60,
        },
    ],
)
def test_t3_bad_llm_answer(world, answer):
    world.llm.answers["TextEvent"] = answer
    [run] = send(world, {"kind": "text", "text": "아무 말"})
    assert status(world, run) == S.FAILED
    assert world.calendar.made == {} and world.discord.posts == {}


def test_t4_same_event_again(world, ask):
    [run] = ask()
    approve(world, run)
    assert ask() == []
    assert len(world.discord.posts) == 1


def test_t5a_same_approval_again(world, ask):
    ask()
    card = world.card()
    world.press(card, "캘린더에 넣기")
    assert world.press(card, "캘린더에 넣기") in (
        "✅ 이미 답한 카드예요",
        "🔒 이미 끝난 카드예요",
    )
    assert len(world.discord.posts) == 1


def test_t6_unknown_write_is_not_sent_again(world, ask):
    [run] = ask()
    world.discord.fail = ResultUnknownError
    # 올라갔는지 모르면 다시 보내지 않고 사람에게 넘긴다
    assert approve(world, run) == S.MANUAL_REQUIRED
    world.cards()
    world.desk.work(world.ids["calendar"])
    assert world.discord.tries == 1


def test_t7_card_fails_and_calendar_is_restored(world, ask):
    [run] = ask()
    world.discord.fail = RejectedError
    assert approve(world, run) == S.COMPENSATED
    assert title(world) == "민지 만나기"
    events = world.session.scalars(select(Audit.event).where(Audit.run_id == run)).all()
    assert "undo" in events


def test_t8_restore_fails(world, ask):
    [run] = ask()
    world.discord.fail = RejectedError
    world.calendar.fail["undo"] = RejectedError
    assert approve(world, run) == S.MANUAL_REQUIRED
    assert title(world) == "민지 만나기 · 파스타"  # 남은 변경
    world.cards()
    row = world.session.get(Run, run)
    assert "비밀 원문" not in str(row.errors)


def test_text_request_and_overlap(world, ask):
    start = world.clock + timedelta(days=3)
    world.llm.answers["TextEvent"] = {
        "is_event": True,
        "title": "저녁",
        "date": f"{start:%Y-%m-%d}",
        "start_time": "19:00",
        "minutes": 60,
    }
    world.desk.submit("calendar", {"kind": "text", "text": "사흘 뒤 7시 저녁"})
    card = world.card()
    assert any("다른 일정이 있어요" in line for line in card.lines)
    world.press(card, "겹쳐도 넣기")
    [made] = world.calendar.made.values()
    assert made["allow_overlap"] is True


def test_cancel_marks_the_title(world, ask):
    request = {"kind": "cancel", "event_id": "meet"}
    world.desk.submit("calendar", request)
    world.press(world.card(), "캘린더에 넣기")
    assert title(world) == "[취소] 민지 만나기"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"kind": "delete", "event_id": "x"},
        {"kind": "create", "title": "x"},
        {"kind": "text", "text": "  "},
        {"kind": "cancel", "event_id": "x", "url": "https://evil.example"},
    ],
)
def test_bad_request_is_refused(world, payload):
    assert world.desk.submit("calendar", payload).startswith("⚠️")


def test_desk_leaves_other_agents_alone(world):
    """탐지견의 승인을 정린의 채널에 올리거나 거기서 받지 않는다."""
    row = AgentInstallation(workspace_id=world.globe, agent="dog")
    world.session.add(row)
    world.session.flush()
    assert set(world.desk.installations()) == {"calendar", "organizer", "fridge"}


def test_calendar_command_does_not_start_the_organizer(world, ask):
    world.calendar.add("team", "팀원 약속", world.clock + timedelta(days=10))
    world.desk.submit("calendar", {"kind": "cancel", "event_id": "meet"})
    world.press(world.card(), "캘린더에 넣기")
    assert world.llm.asked == []


@pytest.mark.parametrize(
    ("busy", "all_day"), [(False, False), (True, False), (True, True)]
)
def test_moving_warns_only_about_busy_events(world, ask, busy, all_day):
    start = (world.clock + timedelta(days=3)).replace(hour=21)
    end = start + timedelta(hours=1)
    # 토요일을 채운 일정이 있으면 오늘이 무슨 요일인지에 따라 겹친다
    for key in [key for key in world.calendar.items if key.startswith("busy")]:
        del world.calendar.items[key]
    world.calendar.add("other", "다른 것", start, all_day=all_day)
    world.calendar.items["other"].busy = busy
    request = {
        "kind": "update",
        "event_id": "meet",
        "title": "민지 만나기",
        "start": start.isoformat(),
        "end": end.isoformat(),
    }
    world.desk.submit("calendar", request)
    lines = world.card().lines
    assert any("다른 일정이 있어요" in line for line in lines) is busy


def expire_and_retry(world, run_id):
    """승인 시간이 지나게 한 뒤 API로 다시 실행한다."""
    world.session.execute(update(Approval).values(expires_at=func.now()))
    assert world.runner.expire_approvals() == [run_id]
    world.cards()
    token = "t" * 32
    api = TestClient(create_app(world.runner, fixed_token(token, "user-1")))
    return api.post(
        f"/runs/{run_id}/retry", headers={"Authorization": f"Bearer {token}"}
    )


def test_expired_calendar_request_is_not_run_again(world, ask):
    [run] = ask()

    response = expire_and_retry(world, run)

    assert (response.status_code, response.json()["code"]) == (409, "RETRY_UNAVAILABLE")
    assert world.session.scalars(select(Run.id)).all() == [run]
    assert [p for p in world.cards() if p.buttons] == []
