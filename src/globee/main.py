"""API 서버. 실행: uv run --env-file .env uvicorn globee.main:app"""

import os

from globee.adapters.discord import open_discord
from globee.adapters.tracing import start_tracing
from globee.agents import AGENTS
from globee.core.api import create_app
from globee.core.auth import fixed_token, keycloak
from globee.core.db import open_checkpointer
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.demo import OWNER

setup_logging()


def notify(agent: str, content: str) -> None:
    open_discord(agent).notify(content)


if endpoint := os.environ.get("PHOENIX_COLLECTOR_ENDPOINT"):
    start_tracing(endpoint)
runner = Runner(
    AGENTS,
    checkpointer=open_checkpointer(),
    send=notify,
    approval_base_url=os.environ.get("APPROVAL_BASE_URL", ""),
)
if issuer := os.environ.get("KEYCLOAK_ISSUER"):
    check_token = keycloak(issuer, audience="globee-api")
else:  # 로그인 서버 없이 개발할 때
    check_token = fixed_token(os.environ["API_TEST_TOKEN"], user=OWNER)
app = create_app(runner, check_token)
