"""등록된 에이전트. 새 에이전트는 AGENTS에 한 줄 추가한다."""

from globee.agents.dog import DogAgent
from globee.core.contract import Agent

AGENTS: list[Agent] = [DogAgent()]
