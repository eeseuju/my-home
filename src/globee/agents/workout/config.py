"""운동 에이전트 설정. 설치마다 agent_installations.config(jsonb)에 저장되고 core가 검증한다.

키나 토큰, 건강 정보는 넣지 않는다.
"""

from datetime import time
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from globee.core.contract import AgentConfig

# 운동 부위. workout_logs, workout_exercises의 category check와 같아야 한다
Part = Literal["상체", "하체", "유산소", "코어"]


class Window(BaseModel):
    """운동을 제안해도 되는 시간대. 운동이 이 안에서 끝나야 한다."""

    start: time
    end: time

    @model_validator(mode="after")
    def _start_before_end(self) -> "Window":
        if self.start >= self.end:
            raise ValueError("시작 시각은 끝 시각보다 빨라야 합니다")
        return self


class SleepWindow(BaseModel):
    """제안하지 않는 시간. 자정을 넘길 수 있다 (예: 22:00~06:30)."""

    start: time
    end: time

    @model_validator(mode="after")
    def _not_empty(self) -> "SleepWindow":
        if self.start == self.end:
            raise ValueError("시작 시각과 끝 시각이 같으면 안 됩니다")
        return self


class WorkoutConfig(AgentConfig):
    # 분할 순서. 이 순서대로 부위를 제안한다
    split: list[Part] = Field(default=["상체", "하체", "유산소", "코어"], min_length=1)
    weekly_goal: int = Field(default=3, ge=1, le=7)
    weekday_window: Window = Window(start=time(18, 0), end=time(21, 30))
    weekend_window: Window = Window(start=time(9, 0), end=time(13, 0))
    sleep_window: SleepWindow = SleepWindow(start=time(22, 0), end=time(6, 30))
    # 일정 앞뒤로 비우는 이동 시간
    travel_minutes: int = Field(default=60, ge=0, le=180)
    # 날씨를 볼 위치 (한국 범위). 안 보내면 서울 시청
    lat: float = Field(default=37.5665, ge=33, le=39)
    lon: float = Field(default=126.9780, ge=124, le=132)
    rain_mm_per_h: float = Field(default=0.5, gt=0)
    snow_cm_per_h: float = Field(default=1.0, gt=0)
    cold_celsius: float = Field(default=-10, ge=-30, le=0)

    @field_validator("split")
    @classmethod
    def _no_duplicates(cls, split: list[str]) -> list[str]:
        if len(split) != len(set(split)):
            raise ValueError("분할에 같은 부위를 두 번 넣을 수 없습니다")
        return split
