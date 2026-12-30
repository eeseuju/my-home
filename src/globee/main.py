"""API 서버. 실행: uv run --env-file .env uvicorn globee.main:app"""

import logging
import os

from globee.adapters.discord import open_discord
from globee.adapters.google_calendar import check_owner, service_email
from globee.adapters.llm import open_llm
from globee.adapters.todoist import check_token as check_todoist_token
from globee.adapters.tracing import decision_feedback, start_tracing
from globee.agents import AGENTS
from globee.core.api import create_app
from globee.core.auth import fixed_token, login_from_env
from globee.core.db import open_checkpointer
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.install import FIRST_GLOBE, OWNER, bot_agents, starter_agents
from globee.web.workout import router as workout_pages

setup_logging()
log = logging.getLogger(__name__)


def notify(agent: str, content: str) -> None:
    open_discord(agent).notify(content)


if endpoint := os.environ.get("PHOENIX_COLLECTOR_ENDPOINT"):
    start_tracing(endpoint)
runner = Runner(
    AGENTS,
    checkpointer=open_checkpointer(),
    send=notify,
    feedback=decision_feedback(),
    bot_agents=bot_agents(),
    bot_owner=OWNER,
    approval_base_url=os.environ.get("APPROVAL_BASE_URL", ""),
)
if login := login_from_env(os.environ):
    check_token, issuer = login
    log.info("로그인 방식: %s", "Keycloak" if issuer else "Supabase")
else:  # 로그인 서버 없이 개발할 때
    check_token, issuer = (
        fixed_token(os.environ["API_TEST_TOKEN"], user=OWNER),
        None,
    )
    log.info("로그인 방식: 시험용 토큰")
# 켜면 누구든 로그인만 해도 요정이 생긴다. 그 뒤의 AI 호출 비용은 주인의 키로 나간다
app = create_app(
    runner,
    check_token,
    login_url=issuer,
    starter=starter_agents(),
    auto_create=os.environ.get("AUTO_CREATE_GLOBE") == "1",
    first=FIRST_GLOBE,
    llm=open_llm,
    check_todoist=check_todoist_token,
    check_calendar=check_owner,
    calendar_account=service_email,
)

app.include_router(workout_pages)
