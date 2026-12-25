"""냉장고 요정 테이블의 모델. sql 폴더의 .sql과 같아야 한다."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Double,
    ForeignKey,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from globee.core.db import Base
from globee.core.models import NEW_ID, NOW

EMPTY = text("''")
NONE = text("'{}'")


class FridgeReceipt(Base):
    __tablename__ = "fridge_receipts"
    __table_args__ = (UniqueConstraint("installation_id", "input_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    input_key: Mapped[str]
    raw_text: Mapped[str | None]
    image: Mapped[bytes | None]
    image_type: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class FridgeItem(Base):
    __tablename__ = "fridge_items"
    __table_args__ = (
        UniqueConstraint("installation_id", "name"),
        CheckConstraint("tracking in ('count', 'approximate', 'pantry')"),
        CheckConstraint("quantity >= 0"),
        CheckConstraint("level in ('enough', 'low', 'finished', 'unsure')"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    name: Mapped[str]
    category: Mapped[str] = mapped_column(server_default=EMPTY)
    tracking: Mapped[str]
    quantity: Mapped[float | None] = mapped_column(Double)
    unit: Mapped[str] = mapped_column(server_default=EMPTY)
    level: Mapped[str] = mapped_column(server_default=text("'unsure'"))
    checked_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=NOW)


class FridgeRecipe(Base):
    __tablename__ = "fridge_recipes"
    __table_args__ = (UniqueConstraint("installation_id", "sheet_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    sheet_key: Mapped[str]
    title: Mapped[str]
    steps: Mapped[str] = mapped_column(server_default=EMPTY)
    source_url: Mapped[str] = mapped_column(server_default=EMPTY)
    complete: Mapped[bool]
    synced_at: Mapped[datetime] = mapped_column(server_default=NOW)


class FridgeRecipeIngredient(Base):
    __tablename__ = "fridge_recipe_ingredients"

    recipe_id: Mapped[UUID] = mapped_column(
        ForeignKey("fridge_recipes.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[float | None] = mapped_column(Double)
    unit: Mapped[str] = mapped_column(server_default=EMPTY)


class FridgeMeal(Base):
    __tablename__ = "fridge_meals"
    __table_args__ = (
        UniqueConstraint("installation_id", "meal_key"),
        CheckConstraint(
            "status in ('asking', 'checking', 'choosing', 'shopping', 'ready',"
            " 'cooked', 'stopped')"
        ),
        CheckConstraint("round >= 1"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=NEW_ID)
    installation_id: Mapped[UUID] = mapped_column(ForeignKey("agent_installations.id"))
    meal_key: Mapped[str]
    visits_mart: Mapped[bool | None]
    status: Mapped[str]
    ask_names: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=NONE)
    round: Mapped[int] = mapped_column(server_default=text("1"))
    shown: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid), server_default=NONE)
    recipe_id: Mapped[UUID | None] = mapped_column(ForeignKey("fridge_recipes.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=NOW)


class FridgeShoppingItem(Base):
    __tablename__ = "fridge_shopping_items"
    __table_args__ = (CheckConstraint("status in ('planned', 'bought', 'excluded')"),)

    meal_id: Mapped[UUID] = mapped_column(
        ForeignKey("fridge_meals.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[float | None] = mapped_column(Double)
    unit: Mapped[str] = mapped_column(server_default=EMPTY)
    status: Mapped[str] = mapped_column(server_default=text("'planned'"))
    bought_at: Mapped[datetime | None]


class FridgeUsage(Base):
    __tablename__ = "fridge_usages"

    meal_id: Mapped[UUID] = mapped_column(
        ForeignKey("fridge_meals.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[float | None] = mapped_column(Double)
    used_up: Mapped[bool] = mapped_column(server_default=text("false"))
