"""API 서버. 실행: uv run --env-file .env uvicorn globee.main:app"""

import os

from globee.agents import AGENTS
from globee.core.api import create_app
from globee.core.db import open_checkpointer
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.demo import OWNER

setup_logging()
runner = Runner(AGENTS, checkpointer=open_checkpointer())
app = create_app(runner, token=os.environ["API_TEST_TOKEN"], user=OWNER)
