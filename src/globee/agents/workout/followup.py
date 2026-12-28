"""기록에서 빠진 것을 찾고 답을 채우는 규칙. DB와 LLM을 쓰지 않는다."""

import re

from globee.core.errors import InvalidInput

MAX_FIELDS = 5  # 입력 창 하나에 넣을 수 있는 칸 수 (Discord 제한)

LABELS = {
    "sets": "세트 수",
    "reps": "한 세트 횟수",
    "weight_kg": "무게(kg)",
    "minutes": "시간(분)",
}
# workout_session_items의 check와 같다
LIMITS = {
    "sets": (1, 20),
    "reps": (1, 100),
    "weight_kg": (0, 500),
    "minutes": (1, 600),
}
_NUMBER = re.compile(r"(\d{1,4}(?:\.\d{1,2})?)\s*(?:kg|킬로|세트|회|번|개|분)?", re.I)


def missing(item: dict) -> list[str]:
    """운동 하나에서 빠진 칸."""
    if item["measure"] == "time":
        needed = ["minutes"]
    else:
        needed = ["sets", "reps"] + (["weight_kg"] if item["uses_weight"] else [])
    return [name for name in needed if item[name] is None]


def fields_to_ask(items: list[dict]) -> dict[str, str]:
    """물어볼 칸 이름 -> 설명. 칸 이름은 '운동 순서.빠진 값'이다. 예: {"0.reps": ...}"""
    found = {
        f"{n}.{name}": f"{item['name'][:25]} {LABELS[name]}"
        for n, item in enumerate(items)
        for name in missing(item)
    }
    return dict(list(found.items())[:MAX_FIELDS])


def fill(items: list[dict], answers: object) -> list[dict]:
    """답을 채운 새 목록. 비운 칸은 모르는 채로 둔다."""
    asked = fields_to_ask(items)
    if not isinstance(answers, dict) or not answers.keys() <= asked.keys():
        raise InvalidInput("물어본 칸만 채워 주세요")
    filled = [dict(item) for item in items]
    written = 0
    for key, value in answers.items():
        if not isinstance(value, str):
            raise InvalidInput("숫자로 적어 주세요. 예: 60")
        if not value.strip():
            continue
        n, name = key.split(".")
        filled[int(n)][name] = _read_number(name, value.strip())
        written += 1
    if not written:
        raise InvalidInput("한 칸은 적거나 건너뛰기를 눌러 주세요")
    return filled


def can_save(item: dict) -> bool:
    """운동 줄로 저장할 수 있는지. 세트, 횟수, 시간이 모두 없으면 기록 원문만 남긴다."""
    return any(item[name] is not None for name in ("sets", "reps", "minutes"))


def _read_number(name: str, value: str) -> float | int:
    low, high = LIMITS[name]
    found = _NUMBER.fullmatch(value)
    number = float(found[1]) if found else -1.0
    if not low <= number <= high or (name != "weight_kg" and number % 1):
        raise InvalidInput(f"{LABELS[name]}: {low}~{high} 사이 숫자로 적어 주세요")
    return number if name == "weight_kg" else int(number)
