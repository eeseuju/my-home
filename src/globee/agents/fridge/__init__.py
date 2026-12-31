"""냉장고 요정. 재고를 대략 기억하고, 있는 재료로 만들 저녁을 정해 준다.

실행은 세 종류다.
- receipt: 영수증이나 글을 읽어 재고에 넣는다
- start: 저녁마다 마트에 들르는지 묻는다
- pick: 만들 수 있는 레시피를 보여 주고, 고르면 Discord에 레시피 카드를 올린다
그 사이의 질문(재료가 충분한지, 샀는지, 요리했는지)은 fridge_meals.status가 기억한다.
결제는 하지 않는다. 살 것은 알려만 주고, "샀어요"라고 답하면 재고에 넣는다.
"""

import base64
import binascii
import hashlib
import logging
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from globee.adapters.discord import Discord, open_discord
from globee.adapters.food_recipes import FoodRecipes, open_food_recipes
from globee.adapters.google_sheets import GoogleSheet, open_sheet
from globee.adapters.llm import ALLOWED_IMAGE_TYPES, ImageInput, OpenAILLM, open_llm
from globee.agents.fridge import rules, store
from globee.agents.fridge.models import (
    FridgeItem,
    FridgeMeal,
    FridgeReceipt,
    FridgeRecipe,
    FridgeRecipeIngredient,
    FridgeShoppingItem,
    FridgeUsage,
)
from globee.agents.fridge.rules import SEOUL
from globee.agents.fridge.schema import READ_RECEIPT, READ_RECIPES, Receipt, RecipesOut
from globee.core import store as core_store
from globee.core.contract import (
    MAX_ATTEMPTS,
    Action,
    AgentConfig,
    ApprovalCard,
    PlatformContext,
    Question,
    Step,
)
from globee.core.db import transaction
from globee.core.errors import InvalidInput, LookupUnavailable, RejectedError, ToolError
from globee.core.states import RunStatus, is_final

log = logging.getLogger(__name__)
MAX_IMAGE = 8 * 1024 * 1024
NEW_RECIPES = 5  # 한 번에 LLM으로 읽을 새 레시피
ENOUGH = 3  # 만들 수 있는 레시피가 이보다 적으면 공공 레시피 DB에서 더 찾는다
SEARCH_NAMES = 3  # 공공 레시피 DB에 물어볼 재고 이름 수
MART, NO_MART, REROLL = "들러요", "안 들러요", "다른 레시피"
STOP = {"stop": "오늘은 요리 안 할래요"}
LEVELS = {"enough": "충분", "low": "조금", "finished": "다 씀", "unsure": "모름"}


class FridgeConfig(AgentConfig):
    evening_hour: int = Field(default=18, ge=0, le=23)
    fresh_days: int = Field(default=7, ge=1, le=30)  # 채소·고기는 며칠 뒤 다시 묻는지
    pantry_days: int = Field(default=30, ge=7, le=90)  # 양념은 며칠 뒤 다시 묻는지
    max_buy: int = Field(default=2, ge=1, le=5)  # 마트에 들를 때 새로 살 재료 수
    recipe_tab: str = Field(default="", max_length=100)  # 비우면 .env의 탭 이름


class FridgeState(TypedDict, total=False):
    item: dict
    stock: list[dict]  # receipt: 재고에 넣을 것
    dropped: list[str]  # receipt: 뺀 것
    options: list[dict]  # pick: 보여 줄 레시피
    seen: bool  # pick: 앞에서 보여 준 레시피가 있는지
    choice: str  # start: 들러요, 안 들러요. pick: 고른 레시피


class FridgeAgent:
    name = "fridge"
    title = "냉장고 요정"
    schedule: str | None = "0 * * * *"  # 매시간. 저녁 시각은 evening_hour가 정한다
    run_on_accept = True
    write_payload: dict = {}  # 산 것을 글로 적는다
    chat_jobs: dict[str, dict] = {
        "장 봐 온 것(영수증 글) 적기": {"text": None},
        "저녁 메뉴 정하기": {"cook": True},
    }
    config_model: type[BaseModel] = FridgeConfig

    def __init__(
        self,
        sheet: Callable[[], GoogleSheet] = open_sheet,
        discord: Callable[[str], Discord] = open_discord,
        llm: Callable[[], OpenAILLM] = open_llm,
        db: Callable[[], AbstractContextManager[Session]] = transaction,
        now: Callable[[], datetime] = lambda: datetime.now(SEOUL),
        recipes: Callable[[], FoodRecipes] = open_food_recipes,
    ) -> None:
        self.sheet, self.discord, self.llm, self.db = sheet, discord, llm, db
        self.now, self.recipes = now, recipes

    # ---------- 접수와 답 ----------

    def accept(self, ctx: PlatformContext, payload: dict) -> str:
        """영수증({"text"} 또는 {"image", "media_type"}), {"cook": true},
        {"stock": {"name", "level"}}, 또는 질문의 답."""
        mine = UUID(ctx.installation_id)
        if "question" in payload:
            return self._answer(mine, payload)
        if payload == {"cook": True}:
            with self.db() as session:
                self._close_ended(session, mine)
                day = f"{self.now():%Y-%m-%d}"
                return str(store.open_meal(session, mine, day, again=True))
        if "stock" in payload:
            return self._correct(mine, payload["stock"])
        return self._receipt(mine, payload)

    def _receipt(self, mine: UUID, payload: dict) -> str:
        text, image = payload.get("text"), payload.get("image")
        values: dict[str, Any]
        if isinstance(image, str):
            try:
                data = base64.b64decode(image, validate=True)
            except (binascii.Error, ValueError):
                raise InvalidInput("사진을 읽을 수 없습니다") from None
            kind = payload.get("media_type")
            if kind not in ALLOWED_IMAGE_TYPES or not 0 < len(data) <= MAX_IMAGE:
                raise InvalidInput("8MB 이하의 PNG, JPEG, WEBP, GIF만 받아요")
            key = hashlib.sha256(data).hexdigest()
            values = {"image": data, "image_type": kind}
        elif isinstance(text, str) and 0 < len(text.strip()) <= 3000:
            # 글은 "계란 10개"처럼 짧아 다음 주에 또 적을 수 있다. 같은 날만 중복으로 본다
            body = f"{self.now():%Y-%m-%d}|{text.strip()}"
            key = hashlib.sha256(body.encode()).hexdigest()
            values = {"raw_text": text.strip()}
        else:
            raise InvalidInput("영수증 사진이나 3000자 이하의 글이 필요합니다")
        with self.db() as session:
            return str(store.add_receipt(session, mine, key, **values))

    def _correct(self, mine: UUID, stock: Any) -> str:
        name = stock.get("name") if isinstance(stock, dict) else None
        level = stock.get("level") if isinstance(stock, dict) else None
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 40:
            raise InvalidInput("재료 이름이 필요합니다")
        if level not in ("enough", "low", "finished"):
            raise InvalidInput("상태는 enough, low, finished 중 하나입니다")
        with self.db() as session:
            store.confirm(session, mine, rules.standard(name), level)
        return rules.standard(name)

    def _answer(self, mine: UUID, payload: dict) -> str:
        meal_id, step = _read_question(payload["question"])
        answer, picks = payload.get("answer"), payload.get("picks") or []
        if not isinstance(picks, list) or not all(isinstance(p, str) for p in picks):
            raise InvalidInput("답의 형식이 올바르지 않습니다")
        chosen = set(picks)
        # 단계 옮기기와 재고 바꾸기를 한 트랜잭션에 둔다. 두 번 눌러도 한 번만 빠진다
        with self.db() as session:
            meal = store.get_meal(session, mine, meal_id)
            if meal is None or f"{meal.status}:{meal.round}" != step:
                raise InvalidInput("이미 지나간 질문이에요")

            def move(new: str, **values: Any) -> None:
                if not store.move_meal(session, meal_id, meal.status, new, **values):
                    raise InvalidInput("이미 지나간 질문이에요")

            now = meal.status
            if answer == "stop":
                move("stopped")
            elif now == "checking" and answer in ("picked", "none"):
                if not chosen <= set(meal.ask_names):
                    raise InvalidInput("고를 수 없는 재료예요")
                move("choosing")
                for name in meal.ask_names:
                    store.confirm(
                        session, mine, name, "enough" if name in chosen else "low"
                    )
            elif now == "shopping" and answer in ("picked", "all", "skip"):
                planned = {i.name for i in store.shopping(session, meal_id, "planned")}
                if not chosen <= planned:
                    raise InvalidInput("고를 수 없는 재료예요")
                move("ready")
                bought = {"picked": chosen, "all": planned, "skip": set()}[answer]
                store.finish_shopping(session, mine, meal_id, bought, self.now())
            elif now == "shopping" and answer == "other":
                move("choosing", round=meal.round + 1)
            elif now == "ready" and answer in ("picked", "cooked"):
                move("cooked")
                store.use_ingredients(session, mine, meal, chosen)
            else:
                raise InvalidInput("고를 수 없는 답이에요")
        return str(meal_id)

    # ---------- 할 일 모으기 ----------

    def erase(self, ctx: PlatformContext) -> None:
        """이 설치의 냉장고, 레시피, 식단, 장보기, 영수증을 지운다."""
        mine = UUID(ctx.installation_id)
        with self.db() as session:
            meals = select(FridgeMeal.id).where(FridgeMeal.installation_id == mine)
            recipes = select(FridgeRecipe.id).where(
                FridgeRecipe.installation_id == mine
            )
            for child, parent, ids in (
                (FridgeUsage, FridgeUsage.meal_id, meals),
                (FridgeShoppingItem, FridgeShoppingItem.meal_id, meals),
            ):
                session.execute(delete(child).where(parent.in_(ids)))
            session.execute(
                delete(FridgeMeal).where(FridgeMeal.installation_id == mine)
            )
            session.execute(
                delete(FridgeRecipeIngredient).where(
                    FridgeRecipeIngredient.recipe_id.in_(recipes)
                )
            )
            session.execute(
                delete(FridgeRecipe).where(FridgeRecipe.installation_id == mine)
            )
            session.execute(
                delete(FridgeItem).where(FridgeItem.installation_id == mine)
            )
            session.execute(
                delete(FridgeReceipt).where(FridgeReceipt.installation_id == mine)
            )

    def collect(self, ctx: PlatformContext) -> list[dict]:
        mine, now = UUID(ctx.installation_id), self.now()
        with self.db() as session:
            self._close_ended(session, mine)
            if now.hour >= ctx.config.evening_hour:
                store.open_meal(session, mine, f"{now:%Y-%m-%d}", again=False)
            items: list[dict] = [
                {"stage": "receipt", "receipt_id": str(i)}
                for i in store.recent_receipts(session, mine)
            ]
            for meal in store.list_meals(session, mine, "asking", "choosing"):
                stage = "start" if meal.status == "asking" else "pick"
                items.append(
                    {"stage": stage, "meal_id": str(meal.id), "round": meal.round}
                )
            runs = core_store.latest_runs(
                session, mine, [self.business_key(item) for item in items]
            )
        ready = []
        for item in items:
            last = runs.get(self.business_key(item))
            if last is None:
                ready.append(item)
            elif last.status == RunStatus.FAILED and last.attempt < MAX_ATTEMPTS:
                ready.append({**item, "attempt": last.attempt + 1})
        return ready

    def _close_ended(self, session: Session, mine: UUID) -> None:
        """거절했거나 더 할 수 없게 끝난 실행의 끼니를 닫는다. 닫아야 새로 시작할 수 있다."""
        keys = [
            (
                meal,
                f"{'start' if meal.status == 'asking' else 'pick'}:{meal.id}:{meal.round}",
            )
            for meal in store.list_meals(session, mine, "asking", "choosing")
        ]
        runs = core_store.latest_runs(session, mine, [key for _, key in keys])
        for meal, key in keys:
            run = runs.get(key)
            if run is None or not is_final(RunStatus(run.status)):
                continue
            if run.status == RunStatus.FAILED and run.attempt < MAX_ATTEMPTS:
                continue
            store.move_meal(session, meal.id, meal.status, "stopped")

    def business_key(self, item: dict) -> str:
        if item["stage"] == "receipt":
            return f"receipt:{item['receipt_id']}"
        return f"{item['stage']}:{item['meal_id']}:{item['round']}"

    # ---------- 그래프 ----------

    def build_graph(self, ctx: PlatformContext) -> StateGraph:
        mine = UUID(ctx.installation_id)
        config: FridgeConfig = ctx.config

        def read_receipt(state: FridgeState) -> dict:
            receipt_id = UUID(state["item"]["receipt_id"])
            with self.db() as session:
                row = store.get_receipt(session, mine, receipt_id)
                known = store.list_stock(session, mine)
                lately = store.bought_lately(session, mine)
            if row is None or (row.raw_text is None and row.image is None):
                raise RejectedError("영수증이 없거나 사진을 지웠습니다")
            images = [ImageInput(row.image, row.image_type or "")] if row.image else []
            found = self.llm().extract(
                READ_RECEIPT,
                f"이미 있는 이름: {', '.join(known) or '없음'}\n\n"
                f"글:\n{row.raw_text or '(사진을 보세요)'}",
                Receipt,
                images=images,
            )
            with self.db() as session:  # 읽었으니 사진은 더 두지 않는다
                store.drop_image(session, receipt_id)
            stock: dict[str, dict] = {}
            dropped = []
            for item in found.items:
                name = rules.standard(item.name)
                if item.kind == "other":
                    dropped.append(f"{name} (먹는 것이 아님)")
                elif name in lately:
                    dropped.append(f"{name} (이미 '샀어요'로 넣음)")
                elif name in stock and stock[name]["unit"] == item.unit:
                    one = stock[name]
                    both = one["quantity"] is not None and item.quantity is not None
                    one["quantity"] = one["quantity"] + item.quantity if both else None
                elif name not in stock:
                    stock[name] = {
                        "name": name,
                        "category": item.category,
                        "tracking": item.tracking,
                        "quantity": item.quantity,
                        "unit": item.unit,
                    }
            return {"stock": list(stock.values()), "dropped": dropped}

        def ask(state: FridgeState) -> dict:
            # 재개하면 이 노드는 처음부터 다시 돈다. 여기서 외부에 쓰지 않는다
            choice = ctx.request_approval(self.approval_card(state)) or ""
            return {"choice": choice}

        def put_in(state: FridgeState) -> dict:
            with self.db() as session:
                store.add_stock(session, mine, state["stock"])
            return {}

        def sync(state: FridgeState) -> dict:
            self._sync(ctx, mine)  # 1차: 내가 모은 구글시트
            return {}

        def begin(state: FridgeState) -> dict:
            """마트 답을 적고, 애매한 재료가 있으면 먼저 묻는 단계로 보낸다."""
            visits = state["choice"] == MART
            limit = config.max_buy if visits else 0  # 살 수 있는 수
            # 2차: 모자라면 공공 레시피 DB. 첫 질문이 늦게 뜨지 않게 답을 받은 뒤에 찾는다
            if state["choice"] in (MART, NO_MART):
                self._search_public(ctx, mine, limit)
            with self.db() as session:
                fits = self._fits(session, mine, config)
                names = rules.names_to_ask(fits, limit)
                store.move_meal(
                    session,
                    UUID(state["item"]["meal_id"]),
                    "asking",
                    "checking" if names else "choosing",
                    visits_mart=visits,
                    ask_names=names,
                )
            return {}

        def recommend(state: FridgeState) -> dict:
            """규칙으로만 고른다. LLM은 쓰지 않는다."""
            with self.db() as session:
                meal = store.get_meal(session, mine, UUID(state["item"]["meal_id"]))
                if meal is None:
                    raise RejectedError("없는 끼니입니다")
                limit = config.max_buy if meal.visits_mart else 0
                fits = rules.cookable(self._fits(session, mine, config), limit)
                shown = {str(i) for i in meal.shown}
                options = []
                for one in [f for f in fits if f.recipe.id not in shown][:3]:
                    row = store.get_recipe(session, UUID(one.recipe.id))
                    buy = one.missing + [
                        n for n in one.recipe.needs if n.name in one.unsure
                    ]
                    options.append(
                        {
                            "id": one.recipe.id,
                            "title": one.recipe.title,
                            "needs": [vars(n) for n in one.recipe.needs],
                            "buy": [vars(n) for n in buy],
                            "steps": row.steps if row else "",
                            "url": row.source_url if row else "",
                            "public": one.recipe.public,
                        }
                    )
            return {"options": options, "seen": bool(shown)}

        def next_round(state: FridgeState) -> dict:
            meal_id = UUID(state["item"]["meal_id"])
            with self.db() as session:
                meal = store.get_meal(session, mine, meal_id)
                # 보여 준 것도 만들 것도 없으면 같은 빈 카드만 나오니 끼니를 닫는다
                if not state["options"] and not (meal and meal.shown):
                    store.move_meal(session, meal_id, "choosing", "stopped")
                    return {}
                # 보여 줄 것이 없었으면 처음부터 다시 돌아가며 보여 준다
                old = list(meal.shown) if meal and state["options"] else []
                store.move_meal(
                    session,
                    meal_id,
                    "choosing",
                    "choosing",
                    round=state["item"]["round"] + 1,
                    shown=old + [UUID(o["id"]) for o in state["options"]],
                )
            return {}

        def post(state: FridgeState) -> dict:
            chosen = _chosen(state)
            ctx.execute([Step("discord.post_message", {"content": _message(chosen)})])
            return {}

        def keep(state: FridgeState) -> dict:
            chosen, meal_id = _chosen(state), UUID(state["item"]["meal_id"])
            with self.db() as session:
                meal = store.get_meal(session, mine, meal_id)
                moved = meal and store.move_meal(
                    session,
                    meal_id,
                    "choosing",
                    "shopping" if chosen["buy"] else "ready",
                    recipe_id=UUID(chosen["id"]),
                    shown=[*meal.shown, UUID(chosen["id"])],
                )
                if moved:
                    needs = [rules.Need(**n) for n in chosen["buy"]]
                    store.plan_shopping(session, meal_id, needs)
            return {}

        def route(state: FridgeState) -> str:
            stage = state["item"]["stage"]
            if stage == "pick":
                again = not state["options"] or state["choice"] == REROLL
                return "next_round" if again else "post"
            return "put_in" if stage == "receipt" else "begin"

        graph = StateGraph(FridgeState)
        graph.add_node("read_receipt", read_receipt)
        graph.add_node("sync", sync)
        graph.add_node("recommend", recommend)
        graph.add_node("ask", ask)
        graph.add_node("put_in", put_in)
        graph.add_node("begin", begin)
        graph.add_node("next_round", next_round)
        graph.add_node("post", post)
        graph.add_node("keep", keep)
        graph.add_conditional_edges(
            START,
            lambda state: state["item"]["stage"],
            {"receipt": "read_receipt", "start": "sync", "pick": "recommend"},
        )
        graph.add_conditional_edges(
            "read_receipt",
            lambda state: "ask" if state["stock"] else "none",
            {"ask": "ask", "none": END},
        )
        graph.add_edge("sync", "ask")
        graph.add_edge("recommend", "ask")
        graph.add_conditional_edges(
            "ask", route, ["put_in", "begin", "next_round", "post"]
        )
        graph.add_edge("post", "keep")
        for last in ("put_in", "begin", "next_round", "keep"):
            graph.add_edge(last, END)
        return graph

    def _fits(
        self, session: Session, mine: UUID, config: FridgeConfig
    ) -> list[rules.Fit]:
        stock, now = store.list_stock(session, mine), self.now()
        return [
            rules.fit(recipe, stock, now, config.fresh_days, config.pantry_days)
            for recipe in store.list_recipes(session, mine)
        ]

    def _sync(self, ctx: PlatformContext, mine: UUID) -> None:
        """시트의 새 레시피만 LLM으로 정리한다. 안 되면 전에 읽어 둔 것을 쓴다."""
        try:
            tab = ctx.config.recipe_tab or os.environ.get("GOOGLE_SHEET_RECIPE_TAB")
            rows = self.sheet().rows(tab or "레시피")
        except LookupUnavailable:
            log.warning("구글시트를 읽지 못해 저장해 둔 레시피를 씁니다")
            return
        with self.db() as session:
            known = store.known_recipes(session, mine)
        found = {r["sheet_key"]: r for row in rows if (r := rules.read_recipe(row))}
        self._save_new(mine, [r for key, r in found.items() if key not in known])

    def _search_public(self, ctx: PlatformContext, mine: UUID, limit: int) -> None:
        """시트 레시피로 만들 수 있는 것이 모자라면, 재고 이름으로 공공 레시피 DB를 찾는다.

        읽기만 하고, 안 되면 시트 레시피만으로 추천한다.
        """
        config: FridgeConfig = ctx.config
        with self.db() as session:
            ready = rules.cookable(self._fits(session, mine, config), limit)
            stock = store.list_stock(session, mine)
            known = store.known_recipes(session, mine)
        names = rules.names_to_search(stock)[:SEARCH_NAMES]
        if len(ready) >= ENOUGH or not names:
            return
        try:
            client = self.recipes()
            rows = [row for name in names for row in client.search(name)]
        except ToolError as error:
            log.warning("공공 레시피 DB를 읽지 못했습니다 (%s)", type(error).__name__)
            return
        found = {r["sheet_key"]: r for row in rows if (r := rules.read_public(row))}
        fresh = [r for key, r in found.items() if key not in known]
        # 공공 레시피는 재료가 많다. 지금 재고로 만들기 쉬운 것부터 LLM에 넘긴다
        fresh.sort(
            key=lambda r: (rules.extra_needed(r["ingredients"], stock), r["title"])
        )
        self._save_new(mine, fresh)

    def _save_new(self, mine: UUID, new: list[dict]) -> None:
        """새 레시피의 재료와 조리 순서를 LLM으로 정리해 저장한다."""
        new = new[:NEW_RECIPES]
        if not new:
            return
        with self.db() as session:
            names = store.list_stock(session, mine)

        def check(answer: RecipesOut) -> str | None:
            if sorted(r.number for r in answer.recipes) != list(range(1, len(new) + 1)):
                return "레시피마다 number를 하나씩 빠짐없이 적어 주세요."
            return None

        listed = "\n\n".join(
            f"[{n}] {r['title']}\n재료: {r['ingredients']}\n조리법: {r['steps']}"
            for n, r in enumerate(new, start=1)
        )
        try:
            answer = self.llm().extract(
                READ_RECIPES,
                f"이미 있는 이름: {', '.join(names) or '없음'}\n\n{listed}",
                RecipesOut,
                check=check,
            )
        except ToolError as error:
            log.warning("새 레시피를 정리하지 못했습니다 (%s)", type(error).__name__)
            return
        with self.db() as session:
            for recipe in answer.recipes:
                row = new[recipe.number - 1]
                store.add_recipe(
                    session,
                    mine,
                    {
                        "sheet_key": row["sheet_key"],
                        "title": row["title"],
                        "source_url": row["source_url"],
                        "steps": "\n".join(recipe.steps) or row["steps"],
                    },
                    [
                        {
                            "name": rules.standard(i.name),
                            "quantity": i.quantity,
                            "unit": i.unit,
                        }
                        for i in recipe.ingredients
                    ],
                )

    # ---------- 화면에 보여 줄 것 ----------

    def approval_card(self, state: FridgeState) -> ApprovalCard:
        stage = state["item"]["stage"]
        if stage == "receipt":
            lines = [f"{i['name']} {_shown_amount(i)}".strip() for i in state["stock"]]
            if state["dropped"]:
                lines.append("뺀 것: " + ", ".join(state["dropped"]))
            return ApprovalCard(
                title="🧾 냉장고에 넣을까요?",
                summary=lines,
                planned=[f"재고에 {len(state['stock'])}가지 넣기"],
                approve_label="넣기",
                reject_label="넣지 않기",
            )
        if stage == "start":
            return ApprovalCard(
                title="🍳 오늘 저녁, 뭐 해 먹을까요?",
                summary=["집에 오는 길에 마트에 들르나요?"],
                planned=["답에 맞춰 레시피를 골라요"],
                approve_label="고르기",
                reject_label=STOP["stop"],
                choices=[MART, NO_MART],
            )
        options = state["options"]
        if not options and not state.get("seen"):
            return ApprovalCard(
                title="지금 만들 수 있는 레시피가 없어요",
                summary=[
                    "재고를 넣거나 Muse에 레시피를 더 모은 뒤 /저녁을 다시 불러 주세요"
                ],
                planned=["오늘 요리 찾기 끝내기"],
                approve_label="알겠어요",
                reject_label=STOP["stop"],
            )
        if not options:
            return ApprovalCard(
                title="지금 만들 수 있는 레시피가 없어요",
                summary=["재고를 넣거나 Muse에 레시피를 더 모아 주세요"],
                planned=["처음부터 다시 찾아보기"],
                approve_label="다시 찾아보기",
                reject_label=STOP["stop"],
            )
        lines = [
            f"{n}. {o['title']} - "
            + (f"살 것: {_names(o['buy'])}" if o["buy"] else "있는 재료로 가능")
            + (" (식품안전나라 레시피)" if o.get("public") else "")
            for n, o in enumerate(options, start=1)
        ]
        return ApprovalCard(
            title="🍳 이런 건 어때요?",
            summary=lines,
            planned=["Discord: 고른 레시피 카드 1개 올리기"],
            approve_label="고르기",
            reject_label=STOP["stop"],
            choices=[f"{n}. {o['title']}"[:75] for n, o in enumerate(options, start=1)]
            + [REROLL],
        )

    def questions(self, ctx: PlatformContext) -> list[Question]:
        mine, found = UUID(ctx.installation_id), []
        with self.db() as session:
            for meal in store.list_meals(
                session, mine, "checking", "shopping", "ready"
            ):
                found.append(_question(session, meal))
        return found

    def overview(self, ctx: PlatformContext) -> list[str]:
        with self.db() as session:
            stock = store.list_stock(session, UUID(ctx.installation_id))
        return [
            f"{s.name}: "
            + (
                rules.amount(s.quantity, s.unit)
                if s.tracking == "count" and s.quantity is not None
                else LEVELS[s.level]
            )
            for s in stock.values()
            if s.level != "finished"
        ] or ["아직 재고가 없어요. 영수증을 올려 주세요"]

    def view(self, ctx: PlatformContext, query: dict[str, str]) -> dict:
        """화면의 '최근 저녁'. at은 그 저녁을 고르기 시작한 때다."""
        with self.db() as session:
            meals = store.recent_meals(session, UUID(ctx.installation_id))
        return {"meals": [{"name": n, "at": at.isoformat()} for n, at in meals]}

    def actions(self, ctx: PlatformContext) -> dict[str, Action]:
        action = self.discord(self.name).post_message_action()
        return {action.name: action}


def _question(session: Session, meal: FridgeMeal) -> Question:
    key = f"meal:{meal.id}:{meal.status}:{meal.round}"
    if meal.status == "checking":
        return Question(
            key,
            "🥕 이 재료들, 충분히 있나요?",
            ["있는 것을 모두 골라 주세요. 고르지 않은 것은 없는 것으로 볼게요"],
            {"none": "하나도 없어요", **STOP},
            picks=list(meal.ask_names),
        )
    recipe = store.get_recipe(session, meal.recipe_id)
    title = recipe.title if recipe else "오늘의 요리"
    if meal.status == "shopping":
        items = store.shopping(session, meal.id, "planned")
        return Question(
            key,
            f"🛒 {title}: 살 것",
            [f"{i.name} {rules.amount(i.quantity, i.unit)}" for i in items]
            + ["산 것을 고르면 냉장고에 넣어 둘게요. 결제는 직접 해 주세요"],
            {
                "all": "전부 샀어요",
                "skip": "빼고 요리할래요",
                "other": REROLL,
                **STOP,
            },
            picks=[i.name for i in items],
        )
    return Question(
        key,
        f"👩‍🍳 {title}, 요리했나요?",
        ["다 쓴 재료가 있으면 골라 주세요. 고르면 요리한 것으로 적어요"],
        {"cooked": "요리했어요", **STOP},
        picks=store.meal_ingredients(session, meal)[:25],
    )


def _read_question(value: Any) -> tuple[UUID, str]:
    try:
        kind, meal_id, step = value.split(":", 2)
        if kind != "meal":
            raise ValueError
        return UUID(meal_id), step
    except (AttributeError, ValueError):
        raise InvalidInput("없는 질문이에요") from None


def _chosen(state: FridgeState) -> dict:
    return state["options"][int(state["choice"].split(".")[0]) - 1]


def _names(needs: list[dict]) -> str:
    return ", ".join(
        f"{n['name']} {rules.amount(n['quantity'], n['unit'])}" for n in needs
    )


def _shown_amount(item: dict) -> str:
    return "" if item["quantity"] is None else f"{item['quantity']:g}{item['unit']}"


def _message(chosen: dict) -> str:
    lines = [f"🍳 **{chosen['title']}**", f"재료: {_names(chosen['needs'])}"]
    if chosen["buy"]:
        lines.append(f"🛒 살 것: {_names(chosen['buy'])}")
    if chosen["steps"]:
        lines.append(chosen["steps"])
    if chosen["url"]:
        lines.insert(1, chosen["url"])
    return "\n".join(lines)[:1900]
