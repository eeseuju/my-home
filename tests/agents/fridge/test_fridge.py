"""냉장고 요정: 영수증에서 재고까지, 저녁 질문에서 재고 차감까지."""

import base64
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from globee.agents.fridge import rules, store
from globee.agents.fridge.models import FridgeReceipt
from globee.agents.fridge.rules import Need, Recipe, Stock
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.errors import RejectedError
from globee.core.models import Approval, Run

NOW = datetime(2026, 12, 24, 18, tzinfo=ZoneInfo("Asia/Seoul"))
PNG = b"\x89PNG\r\n\x1a\nxx"
SHEET = [
    {"레시피명": "계란찜", "재료": "계란 2개, 대파", "조리법": "섞고 찐다"},
    {"레시피명": "두부조림", "재료": "두부 1모, 간장", "조리법": "졸인다"},
    {"레시피명": "비밀 요리", "재료": ""},
]


def need(name, quantity=None, unit=""):
    return {"name": name, "quantity": quantity, "unit": unit}


def bought(name, kind="ingredient", tracking="count", quantity=None, unit=""):
    return {
        "name": name,
        "kind": kind,
        "category": "",
        "tracking": tracking,
        "quantity": quantity,
        "unit": unit,
    }


RECIPES = {
    "recipes": [
        {
            "number": 1,
            "ingredients": [need("계란", 2, "개"), need("파")],
            "steps": ["찐다"],
        },
        {
            "number": 2,
            "ingredients": [need("두부", 1, "모"), need("간장")],
            "steps": ["졸인다"],
        },
        {"number": 3, "ingredients": [], "steps": []},
    ]
}


@pytest.fixture
def kitchen(world):
    world.sheet.table = SHEET
    world.llm.answers["RecipesOut"] = RECIPES
    world.llm.answers["Receipt"] = {
        "items": [
            bought("계란", quantity=10, unit="개"),
            bought("대파", tracking="approximate"),
            bought("휴지", kind="other", quantity=1),
        ]
    }
    return world


def stock(world):
    return store.list_stock(world.session, world.ids["fridge"])


def fill(world):
    world.desk.submit("fridge", {"text": "계란 10개, 대파, 휴지"})
    card = world.card()
    world.press(card, "넣기")
    return card


def test_receipt_goes_into_stock_after_approval(kitchen):
    kitchen.desk.submit("fridge", {"text": "계란 10개, 대파, 휴지"})
    card = kitchen.card()
    assert "계란 10개" in card.lines and "휴지" in card.lines[2]
    assert stock(kitchen) == {}

    kitchen.press(card, "넣기")
    assert stock(kitchen)["계란"].quantity == 10
    assert set(stock(kitchen)) == {"계란", "대파"}
    kitchen.desk.submit("fridge", {"text": "계란 10개, 대파, 휴지"})  # 같은 글
    assert stock(kitchen)["계란"].quantity == 10


def test_receipt_photo_is_deleted_after_reading(kitchen):
    photo = {"image": base64.b64encode(PNG).decode(), "media_type": "image/png"}
    kitchen.desk.submit("fridge", photo)
    [images] = [i for name, _, i in kitchen.llm.asked if name == "Receipt"]
    assert images[0].data == PNG
    [row] = kitchen.session.query(FridgeReceipt).all()
    kitchen.session.refresh(row)
    assert row.image is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"text": " "},
        {"image": "!!", "media_type": "image/png"},
        {"image": base64.b64encode(PNG).decode(), "media_type": "text/html"},
        {"stock": {"name": "계란", "level": "많음"}},
        {"question": "meal:x:y", "answer": "stop"},
    ],
)
def test_bad_input_is_refused(kitchen, payload):
    assert kitchen.desk.submit("fridge", payload).startswith("⚠️")


def test_cook_with_what_is_there_then_use_it_once(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    offer = kitchen.card()
    assert offer.lines[0] == "1. 계란찜 - 있는 재료로 가능"
    assert "두부조림" not in " ".join(offer.lines)
    assert kitchen.discord.posts == {}
    kitchen.press(offer, "1. 계란찜")
    [post] = kitchen.discord.posts.values()
    assert "찐다" in post

    done = kitchen.card()
    assert done.picks == ["계란", "대파"]
    agent = kitchen.runner.agents["fridge"]
    ctx = SimpleNamespace(installation_id=str(kitchen.ids["fridge"]))
    assert agent.view(ctx, {}) == {"meals": []}  # 아직 요리했다고 답하기 전
    kitchen.pick(done, "대파")
    assert stock(kitchen)["계란"].quantity == 8
    assert stock(kitchen)["대파"].level == "finished"
    [meal] = agent.view(ctx, {})["meals"]
    assert meal["name"] == "계란찜" and meal["at"]
    kitchen.pick(done, "대파")  # 한 번 더 눌러도 또 빼지 않는다
    assert stock(kitchen)["계란"].quantity == 8


def test_shopping_goes_into_stock_and_the_receipt_does_not_add_it_again(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "들러요")
    check = kitchen.card()
    assert check.picks == ["간장"]  # 상비 재료는 없다고 보지 않고 묻는다
    kitchen.pick(check, "간장")
    offer = kitchen.card()
    assert "2. 두부조림 - 살 것: 두부 1모" in offer.lines
    kitchen.press(offer, "2. 두부조림")

    buy = kitchen.card()
    assert buy.picks == ["두부"]
    kitchen.press(buy, "전부 샀어요")
    assert stock(kitchen)["두부"].quantity == 1

    kitchen.llm.answers["Receipt"] = {
        "items": [bought("두부", quantity=1, unit="모"), bought("우유", quantity=1)]
    }
    kitchen.desk.submit("fridge", {"text": "마트 영수증: 두부 우유"})
    receipt = next(p for p in kitchen.cards() if "넣을까요" in p.title)
    assert "두부 (이미 '샀어요'로 넣음)" in " ".join(receipt.lines)
    kitchen.press(receipt, "넣기")
    assert stock(kitchen)["두부"].quantity == 1
    assert stock(kitchen)["우유"].quantity == 1


def test_leave_out_and_other_recipe(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "들러요")
    kitchen.pick(kitchen.card(), "간장")
    kitchen.press(kitchen.card(), "2. 두부조림")
    kitchen.press(kitchen.card(), "다른 레시피")
    again = kitchen.card()
    assert [line for line in again.lines if "계란찜" in line]
    assert not [line for line in again.lines if "두부조림" in line]
    kitchen.press(again, "1. 계란찜")
    kitchen.press(kitchen.card(), "요리했어요")
    assert "두부" not in stock(kitchen)


def test_nothing_to_cook_and_stopping_lets_me_start_again(kitchen):
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    empty = kitchen.card()
    assert "만들 수 있는 레시피가 없어요" in empty.title
    kitchen.press(empty, "알겠어요")
    assert [p for p in kitchen.cards() if p.buttons] == []  # 빈 카드를 또 만들지 않는다
    kitchen.desk.submit("fridge", {"cook": True})
    assert "뭐 해 먹을까요" in kitchen.card().title


def egg_roll(text):
    """공공 레시피 DB의 계란말이를 읽으면 그것만, 아니면 시트 레시피를 정리한다."""
    if "계란말이" in text:
        return {
            "recipes": [
                {
                    "number": 1,
                    "ingredients": [need("계란", 3, "개"), need("대파")],
                    "steps": ["부친다"],
                }
            ]
        }
    return RECIPES


PUBLIC_EGG = {
    "seq": "28",
    "title": "계란말이",
    "ingredients": "계란 3개, 대파 10g",
    "steps": "1. 부친다",
}


def test_public_recipes_fill_in_after_the_sheet(kitchen):
    kitchen.recipes.table = {"계란": [PUBLIC_EGG]}
    kitchen.llm.answers["RecipesOut"] = egg_roll
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    offer = kitchen.card()
    assert offer.lines[0] == "1. 계란찜 - 있는 재료로 가능"  # 내 시트 레시피가 먼저다
    assert offer.lines[1] == "2. 계란말이 - 있는 재료로 가능 (식품안전나라 레시피)"
    assert "휴지" not in kitchen.recipes.asked  # 재고에 넣지 않은 것은 묻지 않는다

    kitchen.press(offer, "오늘은 요리 안 할래요")
    asked = len(kitchen.llm.asked)
    kitchen.desk.submit("fridge", {"cook": True})
    assert len(kitchen.llm.asked) == asked  # 이미 저장한 레시피는 다시 정리하지 않는다


def test_public_db_down_still_offers_sheet_recipes(kitchen, monkeypatch):
    monkeypatch.setenv("GLOBE_OWNER_IDS", "user-1")  # 주인 글로브는 Discord에 올린다
    kitchen.recipes.broken = True
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    assert kitchen.card().lines == [
        "1. 계란찜 - 있는 재료로 가능",
        "▶ Discord: 고른 레시피 카드 1개 올리기",
    ]


def test_names_to_search_skip_pantry_and_finished():
    now = datetime(2026, 12, 24, tzinfo=ZoneInfo("Asia/Seoul"))
    stock = {
        "간장": Stock("간장", "pantry"),
        "소금": Stock("소금", "count", 1, "개"),
        "두부": Stock("두부", "count", 0, "모"),
        "우유": Stock("우유", "approximate", level="finished"),
        "대파": Stock("대파", "approximate", checked_at=now - timedelta(days=3)),
        "계란": Stock("계란", "count", 10, "개", checked_at=now),
    }
    assert rules.names_to_search(stock) == ["계란", "대파"]


def test_read_public_needs_a_number_name_and_ingredients():
    assert rules.read_public(PUBLIC_EGG)["sheet_key"] == "public:28"
    assert rules.read_public({**PUBLIC_EGG, "ingredients": ""}) is None


def test_after_showing_everything_it_starts_over(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    kitchen.press(kitchen.card(), "다른 레시피")
    kitchen.press(kitchen.card(), "다시 찾아보기")
    assert kitchen.card().lines[0].startswith("1. 계란찜")


def test_evening_asks_once(kitchen):
    kitchen.runner.run_scheduled("fridge")
    assert kitchen.cards() == []
    kitchen.clock = kitchen.clock.replace(hour=18)
    kitchen.runner.run_scheduled("fridge")
    kitchen.runner.run_scheduled("fridge")
    kitchen.press(kitchen.card(), "오늘은 요리 안 할래요")
    kitchen.runner.run_scheduled("fridge")
    assert [p for p in kitchen.cards() if p.buttons] == []


def test_failed_recipe_card_keeps_the_meal_open(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    kitchen.discord.fail = RejectedError
    said = kitchen.press(kitchen.card(), "1. 계란찜")
    assert "하지 못했어요" in said
    kitchen.discord.fail = None
    kitchen.press(kitchen.card(), "1. 계란찜")  # 다시 물어본 카드
    assert len(kitchen.discord.posts) == 1


HOUR, DAY = timedelta(hours=1), timedelta(days=1)


@pytest.mark.parametrize(
    ("wanted", "item", "answer"),
    [
        (Need("두부"), None, "no"),
        (Need("간장"), None, "unsure"),
        (Need("계란", 2, "개"), Stock("계란", "count", 3, "개"), "yes"),
        (Need("계란", 4, "개"), Stock("계란", "count", 3, "개"), "no"),
        (Need("계란", 1, "판"), Stock("계란", "count", 3, "개"), "unsure"),
        (
            Need("계란", 1, "판"),
            Stock("계란", "count", 3, "개", "enough", NOW - HOUR),
            "yes",
        ),
        (Need("대파"), Stock("대파", "approximate", level="finished"), "no"),
        (
            Need("대파"),
            Stock("대파", "approximate", None, "", "enough", NOW - 3 * DAY),
            "yes",
        ),
        (
            Need("대파"),
            Stock("대파", "approximate", None, "", "enough", NOW - 8 * DAY),
            "unsure",
        ),
        (
            Need("대파"),
            Stock("대파", "approximate", None, "", "low", NOW - HOUR),
            "no",
        ),
        # 개수가 남아 있어도 "조금"이라고 답했으면 개수만 믿지 않는다
        (
            Need("계란", 2, "개"),
            Stock("계란", "count", 3, "개", "low", NOW - HOUR),
            "no",
        ),
        (Need("계란"), Stock("계란", "count", 3, "개", "low", NOW - DAY), "unsure"),
        (
            Need("간장"),
            Stock("간장", "pantry", None, "", "enough", NOW - 20 * DAY),
            "yes",
        ),
    ],
)
def test_have(wanted, item, answer):
    assert rules.have(wanted, item, NOW, 7, 30) == answer


def test_unsure_ingredients_count_as_missing_when_choosing():
    recipe = Recipe("1", "찌개", [Need("두부"), Need("간장"), Need("물")])
    found = rules.fit(recipe, {}, NOW, 7, 30)
    assert rules.cookable([found], 1) == []
    assert rules.cookable([found], 2) == [found]


def expire_and_retry(world, run_id):
    """승인 시간이 지나게 한 뒤 API로 다시 실행한다."""
    world.session.execute(update(Approval).values(expires_at=func.now()))
    assert world.runner.expire_approvals() == [run_id]
    world.cards()
    token = "t" * 32
    api = TestClient(create_app(world.runner, fixed_token(token, "user-1")))
    return api.post(
        f"/runs/{run_id}/retry", headers={"Authorization": f"Bearer {token}"}
    )


def test_expired_offer_is_not_run_again(kitchen):
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), "안 들러요")
    kitchen.card()  # 추천 카드
    [run_id] = kitchen.session.scalars(
        select(Run.id).where(Run.status == "WAITING_APPROVAL")
    )
    before = len(kitchen.session.scalars(select(Run.id)).all())

    response = expire_and_retry(kitchen, run_id)

    assert (response.status_code, response.json()["code"]) == (409, "RETRY_UNAVAILABLE")
    assert len(kitchen.session.scalars(select(Run.id)).all()) == before
    assert [p for p in kitchen.cards() if p.buttons] == []


def test_extra_needed_counts_what_is_not_at_home():
    stock = {"두부": Stock("두부", "count", 1, "모")}
    text = "두부 20g, 애느타리버섯 20g, 된장 5g, 물 300ml"
    assert rules.extra_needed(text, stock) == 1  # 애느타리버섯


@pytest.mark.parametrize(
    ("choice", "searched"), [("안 들러요", True), ("들러요", False)]
)
def test_public_search_counts_only_what_can_be_cooked_today(kitchen, choice, searched):
    # 세 요리 모두 두부를 사야 한다. 마트에 안 가면 만들 수 있는 것이 없는 셈이다
    kitchen.sheet.table = [
        {"레시피명": f"두부 요리 {n}", "재료": "두부 1모", "조리법": "굽는다"}
        for n in range(3)
    ]
    kitchen.llm.answers["RecipesOut"] = {
        "recipes": [
            {"number": n, "ingredients": [need("두부", 1, "모")], "steps": ["굽는다"]}
            for n in (1, 2, 3)
        ]
    }
    fill(kitchen)
    kitchen.desk.submit("fridge", {"cook": True})
    kitchen.press(kitchen.card(), choice)
    assert bool(kitchen.recipes.asked) is searched
