"""운동 에이전트 (핏 글로비). 운동 기록을 보고, 승인되면 운동 일정과 루틴 카드를 만든다."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.workout.config import WorkoutConfig
from globee.agents.workout.models import WorkoutLog
from globee.core.contract import PlatformContext
from globee.core.db import transaction
from globee.core.errors import InvalidInput

SEOUL = ZoneInfo("Asia/Seoul")
MAX_TEXT = 200  # 기록 원문 최대 글자 수 (앞뒤 공백 제외)
MAX_PAST_DAYS = 14  # 이보다 오래된 날짜의 기록은 받지 않는다
MAX_KEY = 100  # input_key 최대 글자 수


def seoul_today() -> date:
    return datetime.now(SEOUL).date()


class WorkoutAgent:
    name = "workout"
    title = "핏 글로비"
    schedule: str | None = "30 6 * * *"  # 매일 06:30
    # 기록할 때마다 실행하지 않고, 다음 06:30 실행에서 모아 처리한다
    run_on_accept = False
    config_model: type[BaseModel] = WorkoutConfig

    def __init__(
        self,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        today: Callable[[], date] = seoul_today,
    ) -> None:
        self.db = db
        self.today = today  # 테스트에서 날짜를 고정할 수 있게 받는다

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        """운동 기록을 검증해 pending으로 저장하고 기록 ID를 돌려준다.

        같은 input_key로 다시 보내면 새로 만들지 않고 처음 기록의 ID를 돌려준다.
        오류 메시지에는 사용자가 쓴 글을 넣지 않는다.
        """
        config: WorkoutConfig = ctx.config
        category = payload.get("category")
        if category not in config.split:
            raise InvalidInput("부위는 설정한 분할 중에서 골라 주세요")
        text = _read_text(payload.get("text"))
        done_on = _read_day(payload.get("done_on"), self.today())
        input_key = payload.get("input_key")
        if (
            not isinstance(input_key, str)
            or not input_key.strip()
            or len(input_key) > MAX_KEY
        ):
            raise InvalidInput("저장 요청 키가 올바르지 않습니다")

        key = {"installation_id": UUID(ctx.installation_id), "input_key": input_key}
        with self.db() as session:
            session.execute(
                insert(WorkoutLog)
                .values(**key, category=category, raw_text=text, done_on=done_on)
                .on_conflict_do_nothing(index_elements=list(key))
            )
            log_id = session.scalar(select(WorkoutLog.id).filter_by(**key))
        return str(log_id)


def _read_text(value: object) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise InvalidInput("운동 기록을 글로 적어 주세요")
    text = value.strip()
    if not 1 <= len(text) <= MAX_TEXT:
        raise InvalidInput(f"운동 기록은 1자 이상 {MAX_TEXT}자 이하로 적어 주세요")
    return text


def _read_day(value: object, today: date) -> date:
    if not isinstance(value, str):
        raise InvalidInput("운동한 날을 YYYY-MM-DD로 넣어 주세요")
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
    except ValueError:
        raise InvalidInput("운동한 날을 YYYY-MM-DD로 넣어 주세요") from None
    if day > today:
        raise InvalidInput("오늘 이후 날짜는 기록할 수 없습니다")
    if day < today - timedelta(days=MAX_PAST_DAYS):
        raise InvalidInput(f"{MAX_PAST_DAYS}일보다 오래된 기록은 넣을 수 없습니다")
    return day
