"""wger 응답을 사전으로 옮기는지. 응답은 지어낸 것이고 wger를 부르지 않는다."""

from sqlalchemy import select

from globee.agents.workout.models import WorkoutExercise
from globee.agents.workout.seed_exercises import fetch, read_exercise, save


def wger(number, name, category=11, language=2):
    return {
        "id": number,
        "category": {"id": category, "name": "Chest"},
        "translations": [{"name": name, "language": language}],
    }


class FakeHttp:
    def __init__(self, *pages):
        self.pages = pages

    def get(self, url, params, timeout):
        self.page = params["offset"] // params["limit"]
        return self

    def raise_for_status(self):
        pass

    def json(self):
        more = self.page + 1 < len(self.pages)
        return {"results": self.pages[self.page], "next": "url" if more else None}


def test_reads_name_part_and_korean_aliases():
    assert read_exercise(wger(1, "Bench Press ")) == {
        "exercise_id": 1,
        "name_en": "Bench Press",
        "aliases_ko": ["벤치프레스", "벤치"],
        "category": "상체",
    }


def test_skips_what_we_cannot_use():
    assert read_exercise(wger(1, "Bankdrücken", language=1)) is None
    assert read_exercise(wger(1, "Bench Press", category=99)) is None


def test_reads_every_page():
    rows = fetch(FakeHttp([wger(1, "A"), wger(2, "B", category=99)], [wger(3, "C")]))
    assert [row["exercise_id"] for row in rows] == [1, 3]


def test_saving_again_updates(session):
    save(session, [read_exercise(wger(1, "Old"))])
    save(session, [read_exercise(wger(1, "Squats", category=9))])

    [row] = session.scalars(
        select(WorkoutExercise).execution_options(populate_existing=True)
    )
    assert (row.name_en, row.category) == ("Squats", "하체")
    assert row.aliases_ko == ["스쿼트"]
