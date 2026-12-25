"""LLM이 매물 글에서 읽어 오는 값. 모두 비울 수 있고, 판단은 rules.py가 한다."""

from typing import Literal

from pydantic import BaseModel


class ListingInfo(BaseModel):
    address: str | None = None
    deposit_manwon: int | None = None
    monthly_rent_manwon: int | None = None
    area_m2: float | None = None
    floor: int | None = None
    house_type: (
        Literal["아파트", "연립다세대", "오피스텔", "단독다가구", "모름"] | None
    ) = None
    building_name: str | None = None
