"""요정 자료 지우기. 지운 설치의 줄만 없어지고 다른 글로브의 것은 남는다."""

from contextlib import nullcontext
from datetime import date

import pytest
from sqlalchemy import func, select

from globee.agents.calendar import CalendarAgent
from globee.agents.calendar.models import CalendarRequest
from globee.agents.dog import DogAgent
from globee.agents.dog.models import DogAsk, DogListing
from globee.agents.forge import ForgeAgent
from globee.agents.forge.models import ForgeReport, ForgeSubmission
from globee.agents.fridge import FridgeAgent
from globee.agents.fridge import models as fridge
from globee.agents.organizer import OrganizerAgent
from globee.agents.organizer import models as organizer
from globee.agents.translator import TranslatorAgent
from globee.agents.translator.models import TranslatorJob
from globee.agents.workout import WorkoutAgent
from globee.agents.workout import models as workout
from globee.core.errors import Busy
from globee.core.models import BotPrompt, Run
from globee.core.runner import Runner

AGENTS = {
    "dog": DogAgent,
    "forge": ForgeAgent,
    "calendar": CalendarAgent,
    "organizer": OrganizerAgent,
    "fridge": FridgeAgent,
    "workout": WorkoutAgent,
    "translator": TranslatorAgent,
}


def _add(session, row):
    session.add(row)
    session.flush()
    return row


def _dog(session, mine):
    listing = _add(session, DogListing(installation_id=mine, business_key="k"))
    _add(session, DogAsk(listing_id=listing.id, installation_id=mine, info={}))


def _forge(session, mine):
    sent = _add(
        session, ForgeSubmission(installation_id=mine, input_key="k", key_id="k")
    )
    _add(
        session,
        ForgeReport(
            installation_id=mine,
            submission_id=sent.id,
            key_id="k",
            excuse_chars=1,
            counted_chars=1,
            safety_stop=False,
        ),
    )


def _calendar(session, mine):
    _add(
        session,
        CalendarRequest(
            installation_id=mine, request_key="k", source="chat", kind="create"
        ),
    )


def _organizer(session, mine):
    like = _add(
        session,
        organizer.OrganizerInterest(
            installation_id=mine, sheet_key="k", kind="gift", title="t"
        ),
    )
    plan = _add(
        session,
        organizer.OrganizerPlan(
            installation_id=mine,
            source_key="k",
            kind="gift",
            target_date=date(2026, 12, 1),
            answer="a",
            status="asking",
        ),
    )
    _add(
        session,
        organizer.OrganizerCandidate(
            plan_id=plan.id, interest_id=like.id, round=1, seq=1, title="t"
        ),
    )


def _fridge(session, mine):
    _add(session, fridge.FridgeReceipt(installation_id=mine, input_key="k"))
    _add(
        session,
        fridge.FridgeItem(installation_id=mine, name="n", tracking="pantry"),
    )
    recipe = _add(
        session,
        fridge.FridgeRecipe(
            installation_id=mine, sheet_key="k", title="t", complete=True
        ),
    )
    _add(session, fridge.FridgeRecipeIngredient(recipe_id=recipe.id, name="n"))
    meal = _add(
        session,
        fridge.FridgeMeal(
            installation_id=mine, meal_key="k", status="asking", recipe_id=recipe.id
        ),
    )
    _add(session, fridge.FridgeShoppingItem(meal_id=meal.id, name="n"))
    _add(session, fridge.FridgeUsage(meal_id=meal.id, name="n"))


def _workout(session, mine):
    log = _add(
        session,
        workout.WorkoutLog(
            installation_id=mine,
            input_key="k",
            category="상체",
            raw_text="t",
            done_on=date(2026, 12, 1),
        ),
    )
    if not session.get(workout.WorkoutExercise, 1):
        _add(
            session,
            workout.WorkoutExercise(exercise_id=1, name_en="n", category="상체"),
        )
    _add(session, workout.WorkoutSessionItem(log_id=log.id, exercise_id=1, sets=1))
    _add(
        session,
        workout.WorkoutQuestion(
            log_id=log.id, installation_id=mine, items=[], asked_on=date(2026, 12, 1)
        ),
    )
    _add(
        session,
        workout.WorkoutBodyMetric(
            installation_id=mine,
            measured_on=date(2026, 12, 1),
            weight_kg=60,
            height_cm=170,
            bmi=20,
        ),
    )


def _translator(session, mine):
    _add(
        session,
        TranslatorJob(
            installation_id=mine, mail_id="m", status="done", summary=["비밀"]
        ),
    )


# (줄을 만드는 함수, 지워져야 하는 모델)
CASES = {
    "dog": (_dog, [DogListing, DogAsk]),
    "forge": (_forge, [ForgeSubmission, ForgeReport]),
    "calendar": (_calendar, [CalendarRequest]),
    "organizer": (
        _organizer,
        [
            organizer.OrganizerInterest,
            organizer.OrganizerPlan,
            organizer.OrganizerCandidate,
        ],
    ),
    "fridge": (
        _fridge,
        [
            fridge.FridgeReceipt,
            fridge.FridgeItem,
            fridge.FridgeRecipe,
            fridge.FridgeRecipeIngredient,
            fridge.FridgeMeal,
            fridge.FridgeShoppingItem,
            fridge.FridgeUsage,
        ],
    ),
    "workout": (
        _workout,
        [
            workout.WorkoutLog,
            workout.WorkoutSessionItem,
            workout.WorkoutQuestion,
            workout.WorkoutBodyMetric,
        ],
    ),
}


def _runner(session, name):
    db = lambda: nullcontext(session)  # noqa: E731
    return Runner([AGENTS[name](db=db)], db=db)


def _count(session, model):
    return session.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("name", CASES)
def test_erase_leaves_the_other_globe(session, install, name):
    fill, models = CASES[name]
    mine, other = install("mine", name), install("other", name)
    fill(session, mine)
    fill(session, other)
    card = {"title": "비밀", "lines": ["비밀"], "run_id": "r"}
    for owner, key in ((mine, "run:a"), (other, "run:b")):
        _add(session, BotPrompt(installation_id=owner, key=key, payload=card))

    _runner(session, name).erase(mine)

    for model in models:
        assert _count(session, model) == 1, model.__name__
    session.expire_all()
    cards = dict(session.execute(select(BotPrompt.key, BotPrompt.payload)).all())
    assert cards["run:a"] == {"run_id": "r", "title": "", "lines": [], "buttons": []}
    assert cards["run:b"] == card


def test_translator_keeps_the_mail_number_and_other_globe(session, install):
    mine, other = install("mine", "translator"), install("other", "translator")
    _translator(session, mine)
    _translator(session, other)

    _runner(session, "translator").erase(mine)

    session.expire_all()
    jobs = {j.installation_id: j for j in session.scalars(select(TranslatorJob))}
    assert (jobs[mine].status, jobs[mine].summary, jobs[mine].mail_id) == (
        "closed",
        [],
        "m",
    )
    assert jobs[other].summary == ["비밀"]


def test_unfinished_run_blocks_erase(session, install):
    mine = install("mine", "calendar")
    _calendar(session, mine)
    _add(session, Run(installation_id=mine, business_key="k", status="RECEIVED"))

    with pytest.raises(Busy):
        _runner(session, "calendar").erase(mine)

    assert _count(session, CalendarRequest) == 1


def test_erase_keeps_the_ids_needed_for_manual_recovery(session, install):
    mine = install("mine", "calendar")
    run = _add(
        session,
        Run(
            installation_id=mine,
            business_key="k",
            status="MANUAL_REQUIRED",
            external_ids={"calendar.create_event": "event-1"},
        ),
    )

    _runner(session, "calendar").erase(mine)

    session.refresh(run)
    assert run.external_ids == {"calendar.create_event": "event-1"}


def test_working_translation_blocks_erase(session, install):
    mine = install("mine", "translator")
    _add(session, TranslatorJob(installation_id=mine, mail_id="m", status="working"))

    with pytest.raises(Busy):
        _runner(session, "translator").erase(mine)
