"""API 서버. 실행: uv run --env-file .env uvicorn globee.main:app"""

import os

from globee.agents import AGENTS
from globee.core.api import create_app
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.demo import OWNER

setup_logging()
app = create_app(Runner(AGENTS), token=os.environ["API_TEST_TOKEN"], user=OWNER)
