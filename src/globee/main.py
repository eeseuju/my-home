"""API 서버. 실행: uv run --env-file .env uvicorn globee.main:app"""

import os

from globee.adapters.discord import open_discord
from globee.agents import AGENTS
from globee.core.api import create_app
from globee.core.db import open_checkpointer
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.demo import OWNER
from globee.install import bot_agents

setup_logging()


def notify(agent: str, content: str) -> None:
    open_discord(agent).notify(content)


runner = Runner(
    AGENTS,
    checkpointer=open_checkpointer(),
    send=notify,
    bot_agents=bot_agents(),
    approval_base_url=os.environ.get("APPROVAL_BASE_URL", ""),
)
app = create_app(runner, token=os.environ["API_TEST_TOKEN"], user=OWNER)
