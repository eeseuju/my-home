"""운동 기록을 나눈 LLM 출력의 형식. 값의 범위는 workout_session_items의 check와 같다."""

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Item(BaseModel):
    """운동 하나. 글에 없는 값은 null이다."""

    exercise_id: int
    # 횟수로 세는 운동인지, 시간으로 재는 운동인지 (예: 플랭크, 러닝은 time)
    measure: Literal["reps", "time"]
    # 바벨, 덤벨, 기구처럼 무게를 정하고 하는 운동인지. 맨몸 운동이면 거짓
    uses_weight: bool
    sets: int | None = Field(ge=1, le=20)
    reps: int | None = Field(ge=1, le=100)
    weight_kg: float | None = Field(ge=0, le=500)
    minutes: int | None = Field(ge=1, le=600)


class ParsedLog(BaseModel):
    items: list[Item] = Field(max_length=20)
    has_unknown: bool  # 사전에 없는 운동이 글에 있었는지


def only_known(exercise_ids: set[int]) -> Callable[[ParsedLog], str | None]:
    """사전에 없는 운동을 만들어 내면 다시 답하게 하는 검사."""

    def check(answer: ParsedLog) -> str | None:
        if all(item.exercise_id in exercise_ids for item in answer.items):
            return None
        return "exercise_id는 운동 사전에 있는 번호만 쓰세요."

    return check


class SelectedExercise(BaseModel):
    """운동 사전에서 직접 고른 운동과 기록한 숫자."""

    model_config = ConfigDict(extra="forbid", strict=True)
    exercise_id: int = Field(gt=0, le=2_147_483_647)
    sets: int | None = Field(default=None, ge=1, le=20)
    reps: int | None = Field(default=None, ge=1, le=100)
    weight_kg: float | None = Field(default=None, ge=0, le=500)
    minutes: int | None = Field(default=None, ge=1, le=600)


SELECTED_EXERCISES = TypeAdapter(
    Annotated[list[SelectedExercise], Field(min_length=1, max_length=20)]
)
