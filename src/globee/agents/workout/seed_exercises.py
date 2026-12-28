"""wger 운동 사전을 받아 workout_exercises에 넣는다. 여러 번 돌려도 된다.

실행: uv run python -m globee.agents.workout.seed_exercises
기록에 이미 쓰인 운동이 있을 수 있어, wger에서 없어진 운동도 지우지 않는다.
"""

import argparse
import json
from pathlib import Path

import requests
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.workout.models import WorkoutExercise
from globee.core.db import transaction

URL = "https://wger.de/api/v2/exerciseinfo/"
PAGE = 100
ENGLISH = 2  # wger 언어 번호

# wger 분류 번호 -> 우리 부위
CATEGORIES = {
    8: "상체",  # Arms
    9: "하체",  # Legs
    10: "코어",  # Abs
    11: "상체",  # Chest
    12: "상체",  # Back
    13: "상체",  # Shoulders
    14: "하체",  # Calves
    15: "유산소",  # Cardio
}

# 자주 쓰는 한국어 줄임말. 첫 번째 것을 질문에 보여 준다. 없는 운동은 영어 이름을 쓴다
ALIASES = {
    "bench press": ["벤치프레스", "벤치"],
    "incline bench press": ["인클라인 벤치프레스", "인클벤치"],
    "benchpress dumbbells": ["덤벨 벤치프레스", "덤벨프레스"],
    "pull-ups": ["턱걸이", "풀업"],
    "chin-ups": ["친업"],
    "push ups": ["푸시업", "팔굽혀펴기"],
    "dips": ["딥스"],
    "bent over barbell row": ["바벨로우"],
    "lat pull down (straight back)": ["랫풀다운"],
    "military press": ["밀리터리프레스", "오버헤드프레스"],
    "lateral raises": ["사이드 레터럴 레이즈", "사레레"],
    "biceps curls with barbell": ["바벨컬"],
    "biceps curls with dumbbell": ["덤벨컬"],
    "deadlifts": ["데드리프트", "데드"],
    "squats": ["스쿼트"],
    "front squats": ["프론트 스쿼트"],
    "romanian deadlift": ["루마니안 데드리프트", "루마니안"],
    "leg press": ["레그프레스"],
    "leg extension": ["레그익스텐션"],
    "leg curl": ["레그컬"],
    "barbell lunges": ["바벨 런지"],
    "standing calf raises": ["카프레이즈"],
    "plank": ["플랭크"],
    "crunches": ["크런치"],
    "run": ["러닝", "달리기"],
    "run - treadmill": ["러닝머신", "트레드밀"],
    "cycling": ["자전거", "사이클"],
}


def read_exercise(found: dict) -> dict | None:
    """wger 운동 하나를 우리 행으로 바꾼다. 영어 이름이나 아는 분류가 없으면 None."""
    category = CATEGORIES.get(found["category"]["id"])
    names = [t["name"] for t in found["translations"] if t["language"] == ENGLISH]
    name = names[0].strip() if names else ""
    if category is None or not name:
        return None
    return {
        "exercise_id": found["id"],
        "name_en": name,
        "aliases_ko": ALIASES.get(name.lower(), []),
        "category": category,
    }


def fetch(http: requests.Session) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    while True:
        response = http.get(URL, params={"limit": PAGE, "offset": offset}, timeout=30)
        response.raise_for_status()
        body = response.json()
        rows += [row for one in body["results"] if (row := read_exercise(one))]
        if not body["next"]:
            return rows
        offset += PAGE


def save(session: Session, rows: list[dict]) -> None:
    for row in rows:
        change = {key: value for key, value in row.items() if key != "exercise_id"}
        session.execute(
            insert(WorkoutExercise)
            .values(**row)
            .on_conflict_do_update(index_elements=["exercise_id"], set_=change)
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="핏 글로비 운동 사전을 준비합니다")
    parser.add_argument(
        "--file", type=Path, help="wger exerciseinfo 응답을 저장한 JSON 파일"
    )
    args = parser.parse_args(argv)
    if args.file:
        document = json.loads(args.file.read_text(encoding="utf-8"))
        records = document["results"] if isinstance(document, dict) else document
        rows = [row for record in records if (row := read_exercise(record))]
    else:
        with requests.Session() as http:
            rows = fetch(http)
    if not rows:
        parser.exit(
            1, "사용할 수 있는 운동이 없습니다. 입력 파일과 분류를 확인해 주세요.\n"
        )
    with transaction() as session:
        save(session, rows)
    print(f"운동 {len(rows)}개를 넣었습니다")


if __name__ == "__main__":
    main()
