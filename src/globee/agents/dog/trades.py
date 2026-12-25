"""월별 실거래가(매매, 전월세). 받은 달은 테이블에 두고 다시 쓴다."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.adapters.public_data import PublicData
from globee.agents.dog.models import DogTradeMonth


def load_trades(
    db: Callable[[], AbstractContextManager[Session]],
    public: PublicData,
    house_type: str,
    lawd_cd: str,
    first: date,
    last: date,
    now: datetime,
) -> list[dict]:
    """매매. first의 달부터 last의 달까지."""
    return load_months(
        db, DogTradeMonth, public.trades, house_type, lawd_cd, first, last, now
    )


def load_months(
    db: Callable[[], AbstractContextManager[Session]],
    model: Any,  # DogTradeMonth나 DogRentMonth. 칸이 같다
    fetch: Callable[[str, str, str], list[dict]],
    house_type: str,
    lawd_cd: str,
    first: date,
    last: date,
    now: datetime,
) -> list[dict]:
    """저장한 달은 다시 쓰고 나머지만 받는다. 한 달이라도 못 받으면 예외가 난다."""
    trades: list[dict] = []
    for month in range(first.year * 12 + first.month - 1, last.year * 12 + last.month):
        ym = f"{month // 12}{month % 12 + 1:02}"
        # 신고와 해제가 늦게 들어온다. 최근 3개월은 하루, 그 전은 7일마다 다시 받는다
        recent = now.year * 12 + now.month - 1 - month < 3
        with db() as session:
            saved = session.get(
                model, (house_type, lawd_cd, ym), populate_existing=True
            )
        if saved and now - saved.fetched_at < timedelta(days=1 if recent else 7):
            trades += saved.trades
            continue
        got = fetch(house_type, lawd_cd, ym)
        with db() as session:
            session.execute(
                insert(model)
                .values(house_type=house_type, lawd_cd=lawd_cd, ym=ym, trades=got)
                .on_conflict_do_update(
                    index_elements=["house_type", "lawd_cd", "ym"],
                    set_={"trades": got, "fetched_at": func.now()},
                )
            )
        trades += got
    return trades
