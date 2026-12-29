"""관리자가 화면에서 바꾸는 설정. 바꾼 적이 없으면 부르는 쪽이 준 기본값을 쓴다."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from globee.core.models import SettingChange

AUTO_CREATE_GLOBE = "auto_create_globe"
DAILY_LLM_LIMIT = "daily_llm_limit"
STARTER_AGENTS = "starter_agents"
AFFINITY = "affinity"  # AgentConfig의 affinity_ 칸 전부
WORDS = "words"  # {문구 이름: 바꾼 글}
LLM_MODEL = "llm_model"  # 빈 글이면 .env의 LLM_MODEL
# 주인이 아닌 사람 한 명의 하루 AI 호출. 비용이 주인의 키로 나가서 작게 잡았다
DEFAULT_DAILY_LLM_LIMIT = 20
MAX_DAILY_LLM_LIMIT = 1000


def latest(session: Session, name: str) -> SettingChange | None:
    return session.scalar(
        select(SettingChange)
        .filter_by(name=name)
        .order_by(SettingChange.id.desc())
        .limit(1)
    )


def value(session: Session, name: str, default: Any) -> Any:
    found = latest(session, name)
    return default if found is None else found.value


def change(session: Session, name: str, new: Any, by: str) -> None:
    session.add(SettingChange(name=name, value=new, changed_by=by))
    session.flush()


def history(session: Session) -> list[dict]:
    """누가 언제 무엇을 바꿨는지, 새 것부터 50개. 바꾼 값은 담지 않는다."""
    rows = session.execute(
        select(SettingChange.name, SettingChange.changed_by, SettingChange.changed_at)
        .order_by(SettingChange.id.desc())
        .limit(50)
    )
    return [dict(row) for row in rows.mappings()]
