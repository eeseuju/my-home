"""등록된 에이전트. 새 에이전트는 AGENTS에 한 줄 추가한다."""

from globee.agents.calendar import CalendarAgent
from globee.agents.dog import DogAgent
from globee.agents.forge import ForgeAgent
from globee.agents.fridge import FridgeAgent
from globee.agents.organizer import OrganizerAgent
from globee.agents.translator import TranslatorAgent
from globee.agents.workout import WorkoutAgent
from globee.core.contract import Agent

AGENTS: list[Agent] = [
    DogAgent(),
    CalendarAgent(),
    OrganizerAgent(),
    FridgeAgent(),
    ForgeAgent(),
    WorkoutAgent(),
    TranslatorAgent(),
]
