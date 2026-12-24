"""등록된 에이전트. 새 에이전트는 AGENTS에 한 줄 추가한다."""

import globee.agents.workout.models  # noqa: F401  운동 모델을 Base에 등록. WorkoutAgent가 생기면 지운다
from globee.agents.dog import DogAgent
from globee.agents.forge import ForgeAgent
from globee.core.contract import Agent

AGENTS: list[Agent] = [DogAgent(), ForgeAgent()]
