"""기록을 운동별로 나누고 빠진 것만 묻는지. LLM은 가짜를 쓴다."""

from contextlib import nullcontext
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from globee.agents.workout import WorkoutAgent
from globee.agents.workout.models import (
    WorkoutExercise,
    WorkoutLog,
    WorkoutQuestion,
    WorkoutSessionItem,
)
from globee.core import store
from globee.core.errors import InvalidInput, RejectedError
from globee.core.models import AgentInstallation, Audit
from globee.core.runner import Runner
from globee.core.states import RunStatus
from tests.fairies_world import FakeLLM

SPOT = {"lat": 37.5, "lon": 127.0}  # 가상 위치
LOG = {
    "category": "상체",
    "text": "벤치 5x5 60",
    "done_on": "2026-12-23",
    "input_key": "save-1",
}
BENCH, PULLUP, RUN = 1, 2, 3  # 시험용 번호. 실제 wger ID가 아니다


def item(exercise_id=BENCH, **values):
    empty = dict.fromkeys(("sets", "reps", "weight_kg", "minutes"))
    kind = {"measure": "reps", "uses_weight": exercise_id == BENCH}
    return {"exercise_id": exercise_id, **kind, **empty, **values}


FULL = item(sets=5, reps=5, weight_kg=60)


class Gym:
    """운동 요정 하나가 설치된 글로브."""

    def __init__(self, session, installation):
        self.session, self.id = session, installation
        self.today = date(2026, 12, 24)
        self.llm = FakeLLM()
        self.answer(FULL)
        db = lambda: nullcontext(session)  # noqa: E731
        agent = WorkoutAgent(db=db, today=lambda: self.today, llm=lambda: self.llm)
        self.runner = Runner([agent], db=db)

    def answer(self, *items, has_unknown=False):
        parsed = {"items": list(items), "has_unknown": has_unknown}
        self.llm.answers["ParsedLog"] = parsed

    def write(self, **changes):
        return self.runner.submit(self.id, {**LOG, **changes})

    def reply(self, question, answer="written", **fields):
        self.runner.submit(
            self.id, {"question": question.id, "answer": answer, "fields": fields}
        )

    def questions(self):
        return self.runner.questions(self.id)

    def items(self):
        rows = self.session.scalars(select(WorkoutSessionItem)).all()
        return [(r.exercise_id, r.sets, r.reps, r.weight_kg, r.minutes) for r in rows]

    def status(self, log_id):
        return self.session.get(WorkoutLog, log_id).parse_status


@pytest.fixture
def empty_gym(session, install):
    installation = install(agent="workout")
    row = session.get(AgentInstallation, installation)
    row.config = SPOT
    row.installed_at = datetime(2026, 12, 21, tzinfo=ZoneInfo("Asia/Seoul"))
    session.flush()
    return Gym(session, installation)


@pytest.fixture
def gym(session, empty_gym):
    for number, name, aliases, category in (
        (BENCH, "Bench Press", ["벤치프레스", "벤치"], "상체"),
        (PULLUP, "Pull-ups", [], "상체"),
        (RUN, "Run", ["러닝"], "유산소"),
    ):
        session.add(
            WorkoutExercise(
                exercise_id=number, name_en=name, aliases_ko=aliases, category=category
            )
        )
    session.flush()
    return empty_gym


def test_full_log_is_split_without_asking(gym):
    log_id = gym.write()

    assert gym.items() == [(BENCH, 5, 5, 60, None)]
    assert gym.status(log_id) == "ok"
    assert gym.questions() == []


def test_llm_sees_only_the_chosen_part(gym):
    gym.write()

    [(_, sent, _)] = gym.llm.asked
    assert "벤치 5x5 60" in sent
    assert "Pull-ups" in sent
    assert "Run" not in sent


def test_asks_only_what_is_missing(gym):
    gym.answer(FULL, item(PULLUP, sets=3))
    gym.write()

    [question] = gym.questions()
    assert question.fields == {"1.reps": "Pull-ups 한 세트 횟수"}
    assert question.options == {"skip": "건너뛰기"}


def test_answer_fills_the_log_and_is_not_asked_again(gym):
    gym.answer(item())
    log_id = gym.write()
    assert gym.items() == []  # 세트, 횟수, 시간이 모두 없으면 줄로 저장하지 못한다

    [question] = gym.questions()
    assert question.fields == {
        "0.sets": "벤치프레스 세트 수",
        "0.reps": "벤치프레스 한 세트 횟수",
        "0.weight_kg": "벤치프레스 무게(kg)",
    }
    # 무게는 비웠다. 그래도 다시 묻지 않는다
    gym.reply(question, **{"0.sets": "5세트", "0.reps": " 8 ", "0.weight_kg": ""})

    assert gym.items() == [(BENCH, 5, 8, None, None)]
    assert gym.questions() == []
    assert gym.status(log_id) == "ok"
    with pytest.raises(InvalidInput):
        gym.reply(question, **{"0.weight_kg": "60"})


def test_skip_keeps_what_was_written(gym):
    gym.answer(item(sets=5, reps=5))
    gym.write()

    gym.reply(gym.questions()[0], answer="skip")

    assert gym.items() == [(BENCH, 5, 5, None, None)]
    assert gym.questions() == []


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"0.weight_kg": " "},
        {"0.weight_kg": "무겁게"},
        {"0.weight_kg": "501"},
        {"0.weight_kg": "-5"},
        {"0.reps": "5"},  # 묻지 않은 칸
        {"0.weight_kg": 60},
    ],
)
def test_bad_answer_keeps_the_question_open(gym, fields):
    gym.answer(item(sets=5, reps=5))
    gym.write()

    with pytest.raises(InvalidInput) as caught:
        gym.reply(gym.questions()[0], **fields)

    assert "무겁게" not in str(caught.value)
    assert gym.items() == [(BENCH, 5, 5, None, None)]
    assert len(gym.questions()) == 1


def test_sets_must_be_whole_numbers(gym):
    gym.answer(item(reps=5, weight_kg=60))
    gym.write()

    with pytest.raises(InvalidInput):
        gym.reply(gym.questions()[0], **{"0.sets": "2.5"})


@pytest.mark.parametrize("bad", ["", "missing:", "missing:없음", "other:1", None])
def test_unknown_question_is_refused(gym, bad):
    with pytest.raises(InvalidInput):
        gym.runner.submit(gym.id, {"question": bad, "answer": "skip"})


def test_other_globe_cannot_answer(gym, session, install):
    gym.answer(item(sets=5, reps=5))
    gym.write()
    other = install(agent="workout")
    session.get(AgentInstallation, other).config = SPOT
    session.flush()

    answer = {"question": gym.questions()[0].id, "answer": "skip"}
    with pytest.raises(InvalidInput):
        gym.runner.submit(other, answer)
    assert gym.runner.questions(other) == []


def test_cardio_asks_only_minutes(gym):
    gym.answer(item(RUN, measure="time"))
    gym.write(category="유산소", text="러닝")

    [question] = gym.questions()
    assert question.fields == {"0.minutes": "러닝 시간(분)"}
    gym.reply(question, **{"0.minutes": "30분"})
    assert gym.items() == [(RUN, None, None, None, 30)]


def test_asks_at_most_five_fields(gym):
    gym.answer(item(), item(), item())
    gym.write()

    assert len(gym.questions()[0].fields) == 5


def test_old_question_goes_away(gym):
    gym.answer(item(sets=5, reps=5))
    gym.write()

    gym.today = date(2026, 12, 25)
    assert len(gym.questions()) == 1
    gym.today = date(2026, 12, 26)
    assert gym.questions() == []


@pytest.mark.parametrize("items", [[], [FULL]])
def test_unknown_exercise_needs_review(gym, items):
    gym.answer(*items, has_unknown=True)
    log_id = gym.write()

    assert gym.status(log_id) == "needs_review"
    assert len(gym.items()) == len(items)  # 아는 운동은 저장한다


def test_made_up_exercise_is_never_saved(gym):
    gym.answer(item(999, sets=5, reps=5))
    log_id = gym.write()

    assert gym.items() == []
    assert gym.status(log_id) == "pending"


def test_failed_log_is_kept_and_tried_once_more(gym):
    gym.llm.answers["ParsedLog"] = RejectedError
    log_id = gym.write()
    assert gym.status(log_id) == "pending"  # 기록은 남는다

    gym.runner.run_pending(gym.id)  # 다음 06:30
    gym.runner.run_pending(gym.id)

    assert len(gym.llm.asked) == 2
    assert gym.status(log_id) == "needs_review"


def test_retry_after_failure_can_succeed(gym):
    gym.llm.answers["ParsedLog"] = RejectedError
    log_id = gym.write()
    gym.answer(FULL)

    gym.runner.run_pending(gym.id)

    assert gym.status(log_id) == "ok"
    assert len(gym.items()) == 1


def test_same_save_is_split_once(gym):
    assert gym.write() == gym.write()

    assert len(gym.llm.asked) == 1
    assert len(gym.items()) == 1


def test_log_waits_until_the_dictionary_is_filled(empty_gym):
    log_id = empty_gym.write()

    assert empty_gym.llm.asked == []
    assert empty_gym.status(log_id) == "pending"


def test_missing_category_waits_without_blocking_ready_records(empty_gym, session):
    gym = empty_gym
    cardio_id = gym.write(category="유산소", text="러닝머신 뛰었음", input_key="cardio")
    strength_id = gym.write(text="벤치 5x5")
    session.add(
        WorkoutExercise(exercise_id=BENCH, name_en="Bench Press", category="상체")
    )
    session.flush()

    gym.runner.run_pending(gym.id)

    assert gym.status(strength_id) == "ok"
    assert gym.status(cardio_id) == "pending"
    assert len(gym.llm.asked) == 1
    assert store.latest_runs(session, gym.id, [f"log:{cardio_id}"]) == {}

    session.add(
        WorkoutExercise(exercise_id=RUN, name_en="Treadmill", category="유산소")
    )
    session.flush()
    gym.answer(item(RUN, measure="time", minutes=20))
    gym.runner.run_pending(gym.id)

    assert gym.status(cardio_id) == "ok"
    assert len(gym.llm.asked) == 2
    assert (RUN, None, None, None, 20) in gym.items()


def test_raw_text_stays_out_of_records(gym, session):
    gym.answer(item(sets=5, reps=5))
    log_id = gym.write(text="비밀 벤치")

    [question] = session.scalars(select(WorkoutQuestion))
    assert "비밀" not in str(question.items)
    run = store.latest_runs(session, gym.id, [f"log:{log_id}"])[f"log:{log_id}"]
    graph = gym.runner.checkpointer.get(
        {"configurable": {"thread_id": f"workout:{run.id}"}}
    )
    assert "비밀" not in str(graph)
    assert "비밀" not in str([vars(a) for a in session.scalars(select(Audit))])


def test_overview_counts_days_not_logs(gym):
    gym.write()
    gym.write(input_key="save-2")
    gym.write(input_key="save-3", done_on="2026-12-20")  # 지난주 일요일

    assert gym.runner.overview(gym.id) == ["이번 주 운동 1일 (목표 3일)"]
    count = gym.session.scalar(select(func.count()).select_from(WorkoutLog))
    assert count == 3


def test_bench_only_asks_for_weight(gym, session):
    gym.answer(item(sets=5, reps=5))
    log_id = gym.write(text="벤치 5x5")

    [question] = gym.questions()
    assert question.fields == {"0.weight_kg": "벤치프레스 무게(kg)"}
    gym.reply(question, **{"0.weight_kg": "60"})

    assert gym.items() == [(BENCH, 5, 5, 60, None)]
    assert gym.status(log_id) == "ok"
    assert gym.questions() == []
    assert session.scalar(select(WorkoutQuestion)).status == "answered"
    assert (
        store.latest_runs(session, gym.id, [f"log:{log_id}"])[f"log:{log_id}"].status
        == RunStatus.SKIPPED
    )


def test_treadmill_skip_leaves_no_workout_item(gym, session):
    exercise = session.get(WorkoutExercise, RUN)
    exercise.aliases_ko = ["러닝머신"]
    gym.answer(item(RUN, measure="time"))
    log_id = gym.write(category="유산소", text="러닝머신 뛰었음")

    [question] = gym.questions()
    assert question.fields == {"0.minutes": "러닝머신 시간(분)"}
    gym.reply(question, answer="skip")

    assert gym.items() == []
    assert gym.questions() == []
    assert session.scalar(select(WorkoutQuestion)).status == "skipped"
    assert gym.status(log_id) == "ok"
    assert session.get(WorkoutLog, log_id).raw_text == "러닝머신 뛰었음"


def test_day_only_preserves_activity_without_creating_items(gym, session):
    log_id = gym.write(mode="day", text=None, done_on="2026-12-24")

    assert gym.status(log_id) == "ok"
    assert gym.items() == []
    assert gym.questions() == []
    assert gym.llm.asked == []
    assert gym.runner.overview(gym.id) == ["이번 주 운동 1일 (목표 3일)"]


def test_selected_workout_is_saved_without_llm_and_is_idempotent(gym):
    payload = {
        "mode": "selected",
        "text": None,
        "items": [
            {"exercise_id": BENCH, "sets": 5, "reps": 5, "weight_kg": 60},
            {"exercise_id": PULLUP, "sets": 3, "reps": 8},
        ],
    }
    log_id = gym.write(**payload)

    assert gym.write(**payload) == log_id
    assert gym.status(log_id) == "ok"
    assert sorted(gym.items()) == [(BENCH, 5, 5, 60, None), (PULLUP, 3, 8, None, None)]
    assert gym.questions() == []
    assert gym.llm.asked == []


def test_selected_cardio_saves_minutes_without_llm(gym):
    gym.write(
        mode="selected",
        category="유산소",
        text=None,
        items=[{"exercise_id": RUN, "minutes": 20}],
    )

    assert gym.items() == [(RUN, None, None, None, 20)]
    assert gym.llm.asked == []


@pytest.mark.parametrize(
    "payload",
    [
        {"exercise_id": RUN, "sets": 2, "reps": 4},
        {"exercise_id": BENCH, "sets": 0, "reps": 4},
        {"exercise_id": BENCH, "sets": 2, "reps": True},
        {"exercise_id": BENCH, "sets": 2},
    ],
)
def test_selected_workout_rejects_invalid_numbers_or_wrong_part(gym, session, payload):
    with pytest.raises(InvalidInput):
        gym.write(mode="selected", text=None, items=[payload])

    assert session.scalar(select(func.count()).select_from(WorkoutLog)) == 0
    assert gym.items() == []
    assert gym.llm.asked == []


def test_picker_only_lists_curated_exercises_in_the_selected_category(gym, session):
    records = [
        (73, "Bench Press", "상체"),
        (1548, "Stair Master", "유산소"),
        (1104, "Walking", "유산소"),
        (530, "Run - Treadmill", "유산소"),
        (624, "Stationary Bike", "유산소"),
        (177, "Cycling", "유산소"),
    ]
    session.add_all(
        WorkoutExercise(exercise_id=number, name_en=name, category=part)
        for number, name, part in records
    )
    session.flush()

    assert gym.runner.view(gym.id, {"category": "상체"}) == {
        "exercises": [{"id": 73, "name": "벤치프레스"}],
    }
    assert gym.runner.view(gym.id, {"category": "유산소"}) == {
        "exercises": [
            {"id": 1548, "name": "천국의 계단"},
            {"id": 1104, "name": "걷기"},
            {"id": 530, "name": "러닝머신"},
            {"id": 624, "name": "자전거"},
        ],
    }
