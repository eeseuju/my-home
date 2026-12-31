"""냉장고 요정 테이블의 읽기와 쓰기."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.fridge import rules
from globee.agents.fridge.models import (
    FridgeItem,
    FridgeMeal,
    FridgeReceipt,
    FridgeRecipe,
    FridgeRecipeIngredient,
    FridgeShoppingItem,
    FridgeUsage,
)

KEEP_IMAGE = timedelta(days=7)

# ---------- 영수증 ----------


def add_receipt(session: Session, mine: UUID, input_key: str, **values) -> UUID:
    key = {"installation_id": mine, "input_key": input_key}
    session.execute(
        insert(FridgeReceipt)
        .values(**key, **values)
        .on_conflict_do_nothing(index_elements=list(key))
    )
    return session.scalars(select(FridgeReceipt.id).filter_by(**key)).one()


def recent_receipts(session: Session, mine: UUID) -> list[UUID]:
    """7일이 지난 사진을 지우고, 그 안에 받은 영수증을 돌려준다."""
    old = FridgeReceipt.created_at < func.now() - KEEP_IMAGE
    session.execute(
        update(FridgeReceipt)
        .where(FridgeReceipt.installation_id == mine, old)
        .where(FridgeReceipt.image.is_not(None))
        .values(image=None)
        .execution_options(synchronize_session=False)
    )
    return list(
        session.scalars(
            select(FridgeReceipt.id)
            .where(FridgeReceipt.installation_id == mine, ~old)
            .order_by(FridgeReceipt.created_at)
        )
    )


def get_receipt(session: Session, mine: UUID, receipt_id: UUID) -> FridgeReceipt | None:
    row = session.get(FridgeReceipt, receipt_id, populate_existing=True)
    return row if row is not None and row.installation_id == mine else None


def drop_image(session: Session, receipt_id: UUID) -> None:
    session.execute(
        update(FridgeReceipt)
        .where(FridgeReceipt.id == receipt_id)
        .values(image=None)
        .execution_options(synchronize_session=False)
    )


# ---------- 재고 ----------


def list_stock(session: Session, mine: UUID) -> dict[str, rules.Stock]:
    rows = session.scalars(
        select(FridgeItem)
        .where(FridgeItem.installation_id == mine)
        .order_by(FridgeItem.name)
        .execution_options(populate_existing=True)
    )
    return {
        r.name: rules.Stock(
            r.name, r.tracking, r.quantity, r.unit, r.level, r.checked_at
        )
        for r in rows
    }


def add_stock(session: Session, mine: UUID, items: Iterable[dict]) -> None:
    """산 재료를 더한다. 단위가 다르거나 양을 모르면 합치지 않고 '모름'으로 둔다."""
    for item in items:
        old = session.scalar(
            select(FridgeItem)
            .filter_by(installation_id=mine, name=item["name"])
            .with_for_update()
        )
        if old is None:
            session.add(
                FridgeItem(
                    installation_id=mine,
                    name=item["name"],
                    category=item.get("category", ""),
                    tracking=item["tracking"],
                    quantity=item["quantity"],
                    unit=item["unit"],
                    level="enough",
                    checked_at=func.now(),
                )
            )
        else:
            left = 0 if old.level == "finished" else old.quantity
            same = left == 0 or old.unit == item["unit"]
            known = left is not None and item["quantity"] is not None
            old.quantity = left + item["quantity"] if same and known else None
            old.unit = item["unit"] or old.unit
            old.level, old.checked_at = "enough", func.now()
            old.updated_at = func.now()
        session.flush()


def confirm(session: Session, mine: UUID, name: str, level: str) -> None:
    """사람이 확인해 준 상태를 적는다. 재고에 없던 상비 재료면 새로 만든다."""
    values: dict = {"level": level, "checked_at": func.now(), "updated_at": func.now()}
    if level == "finished":
        values["quantity"] = None
    session.execute(
        insert(FridgeItem)
        .values(
            installation_id=mine,
            name=name,
            tracking="pantry" if name in rules.PANTRY else "approximate",
            **values,
        )
        .on_conflict_do_update(index_elements=["installation_id", "name"], set_=values)
    )


# ---------- 레시피 ----------


def known_recipes(session: Session, mine: UUID) -> set[str]:
    return set(
        session.scalars(
            select(FridgeRecipe.sheet_key).where(FridgeRecipe.installation_id == mine)
        )
    )


def add_recipe(session: Session, mine: UUID, row: dict, needs: list[dict]) -> None:
    recipe_id = session.scalar(
        insert(FridgeRecipe)
        .values(installation_id=mine, complete=bool(needs), **row)
        .on_conflict_do_nothing(index_elements=["installation_id", "sheet_key"])
        .returning(FridgeRecipe.id)
    )
    if recipe_id is None:
        return
    for need in needs:
        session.execute(
            insert(FridgeRecipeIngredient)
            .values(recipe_id=recipe_id, **need)
            .on_conflict_do_nothing(index_elements=["recipe_id", "name"])
        )


def list_recipes(session: Session, mine: UUID) -> list[rules.Recipe]:
    """재료를 아는 레시피만."""
    found: dict[UUID, rules.Recipe] = {}
    rows = session.execute(
        select(
            FridgeRecipe.id,
            FridgeRecipe.title,
            FridgeRecipe.sheet_key,
            FridgeRecipeIngredient,
        )
        .join(
            FridgeRecipeIngredient, FridgeRecipeIngredient.recipe_id == FridgeRecipe.id
        )
        .where(FridgeRecipe.installation_id == mine, FridgeRecipe.complete)
        .order_by(FridgeRecipe.title, FridgeRecipeIngredient.name)
    )
    for recipe_id, title, key, need in rows:
        public = key.startswith(rules.PUBLIC)
        recipe = found.setdefault(
            recipe_id, rules.Recipe(str(recipe_id), title, [], public)
        )
        recipe.needs.append(rules.Need(need.name, need.quantity, need.unit))
    return list(found.values())


def get_recipe(session: Session, recipe_id: UUID | None) -> FridgeRecipe | None:
    return session.get(FridgeRecipe, recipe_id) if recipe_id else None


# ---------- 한 끼 ----------


def open_meal(session: Session, mine: UUID, day: str, again: bool) -> UUID:
    """오늘의 한 끼. again이면 앞의 것이 끝났을 때만 하나 더 만든다."""
    today = list(
        session.scalars(
            select(FridgeMeal)
            .where(
                FridgeMeal.installation_id == mine,
                FridgeMeal.meal_key.like(f"{day}#%"),
            )
            .order_by(FridgeMeal.created_at, FridgeMeal.meal_key)
            .execution_options(populate_existing=True)
        )
    )
    if today and (not again or today[-1].status not in ("cooked", "stopped")):
        return today[-1].id
    key = {"installation_id": mine, "meal_key": f"{day}#{len(today) + 1}"}
    session.execute(
        insert(FridgeMeal)
        .values(**key, status="asking")
        .on_conflict_do_nothing(index_elements=list(key))
    )
    return session.scalars(select(FridgeMeal.id).filter_by(**key)).one()


def list_meals(session: Session, mine: UUID, *statuses: str) -> list[FridgeMeal]:
    return list(
        session.scalars(
            select(FridgeMeal)
            .where(
                FridgeMeal.installation_id == mine,
                FridgeMeal.status.in_(statuses),
                FridgeMeal.created_at > func.now() - timedelta(days=2),
            )
            .order_by(FridgeMeal.created_at)
            .execution_options(populate_existing=True)
        )
    )


def recent_meals(session: Session, mine: UUID) -> list[tuple[str, datetime]]:
    """요리했다고 답한 한 끼의 (요리 이름, 만든 때). 새 것부터 10개."""
    rows = session.execute(
        select(FridgeRecipe.title, FridgeMeal.created_at)
        .join(FridgeMeal, FridgeMeal.recipe_id == FridgeRecipe.id)
        .where(FridgeMeal.installation_id == mine, FridgeMeal.status == "cooked")
        .order_by(FridgeMeal.created_at.desc(), FridgeMeal.meal_key.desc())
        .limit(10)
    )
    return [(title, at) for title, at in rows]


def get_meal(session: Session, mine: UUID, meal_id: UUID) -> FridgeMeal | None:
    meal = session.get(FridgeMeal, meal_id, populate_existing=True)
    return meal if meal is not None and meal.installation_id == mine else None


def move_meal(session: Session, meal_id: UUID, now: str, new: str, **values) -> bool:
    """지금 단계가 now일 때만 new로 옮긴다. 두 번 누른 답은 거짓."""
    changed = session.scalar(
        update(FridgeMeal)
        .where(FridgeMeal.id == meal_id, FridgeMeal.status == now)
        .values(status=new, **values)
        .returning(FridgeMeal.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None


def plan_shopping(session: Session, meal_id: UUID, needs: list[rules.Need]) -> None:
    session.execute(
        delete(FridgeShoppingItem).where(
            FridgeShoppingItem.meal_id == meal_id,
            FridgeShoppingItem.status == "planned",
        )
    )
    for need in needs:
        session.execute(
            insert(FridgeShoppingItem)
            .values(
                meal_id=meal_id, name=need.name, quantity=need.quantity, unit=need.unit
            )
            .on_conflict_do_nothing(index_elements=["meal_id", "name"])
        )


def shopping(
    session: Session, meal_id: UUID, *statuses: str
) -> list[FridgeShoppingItem]:
    return list(
        session.scalars(
            select(FridgeShoppingItem)
            .where(
                FridgeShoppingItem.meal_id == meal_id,
                FridgeShoppingItem.status.in_(statuses),
            )
            .order_by(FridgeShoppingItem.name)
        )
    )


def bought_lately(session: Session, mine: UUID) -> set[str]:
    """이틀 안에 "샀어요"로 이미 재고에 넣은 재료."""
    return set(
        session.scalars(
            select(FridgeShoppingItem.name)
            .join(FridgeMeal, FridgeMeal.id == FridgeShoppingItem.meal_id)
            .where(
                FridgeMeal.installation_id == mine,
                FridgeShoppingItem.status == "bought",
                FridgeShoppingItem.bought_at > func.now() - timedelta(days=2),
            )
        )
    )


def finish_shopping(
    session: Session, mine: UUID, meal_id: UUID, bought: set[str], now: datetime
) -> None:
    """산 것은 재고에 넣고, 나머지는 빼고 요리하는 것으로 적는다."""
    stock = list_stock(session, mine)
    for item in shopping(session, meal_id, "planned"):
        if item.name not in bought:
            item.status = "excluded"
            continue
        item.status, item.bought_at = "bought", now
        old = stock.get(item.name)
        tracking = "pantry" if item.name in rules.PANTRY else "approximate"
        add_stock(
            session,
            mine,
            [
                {
                    "name": item.name,
                    "tracking": old.tracking if old else tracking,
                    "quantity": item.quantity,
                    "unit": item.unit,
                }
            ],
        )
    session.flush()


def use_ingredients(
    session: Session, mine: UUID, meal: FridgeMeal, used_up: set[str]
) -> None:
    """요리에 쓴 만큼 뺀다. 개수로 세는 것만 숫자를 빼고, 나머지는 다 쓴 것만 적는다."""
    skipped = {i.name for i in shopping(session, meal.id, "excluded")}
    needs = session.scalars(
        select(FridgeRecipeIngredient).where(
            FridgeRecipeIngredient.recipe_id == meal.recipe_id
        )
    ).all()
    for need in needs:
        if need.name in skipped:
            continue
        item = session.scalar(
            select(FridgeItem)
            .filter_by(installation_id=mine, name=need.name)
            .with_for_update()
        )
        if item is None:
            continue
        taken = None
        if need.name in used_up:
            item.level, item.quantity = "finished", None
        elif (
            item.tracking == "count"
            and item.quantity is not None
            and need.quantity is not None
            and item.unit == need.unit
        ):
            taken = min(item.quantity, need.quantity)
            item.quantity -= taken
            if item.quantity <= 0:
                item.level = "finished"
        item.updated_at = func.now()
        session.add(
            FridgeUsage(
                meal_id=meal.id,
                name=need.name,
                quantity=taken,
                used_up=item.level == "finished",
            )
        )
    session.flush()


def meal_ingredients(session: Session, meal: FridgeMeal) -> list[str]:
    return list(
        session.scalars(
            select(FridgeRecipeIngredient.name)
            .where(FridgeRecipeIngredient.recipe_id == meal.recipe_id)
            .order_by(FridgeRecipeIngredient.name)
        )
    )
