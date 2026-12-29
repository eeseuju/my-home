"""시트에 맞는 식당이 없을 때 음식관광 DB에서 고르기."""

from datetime import timedelta

import pytest

from globee.agents.organizer import places, store

STATION = (37.5660, 126.9910)  # 을지로3가 근처


def restaurant(id, name="국수집", north=0.0, price=9000, category="한식", **more):
    menus = [{"name": "칼국수", "price": price}, {"name": "콜라", "price": 2000}]
    return {
        "id": id,
        "name": name,
        "address": "서울특별시 중구 을지로 100",
        "lot_address": "서울특별시 중구 을지로3가 1",
        "lat": STATION[0] + north / 111_000,
        "lon": STATION[1],
        "category": category,
        "hours": "",
        "menus": menus,
        "price_won": price,
        **more,
    }


LANDMARK = {"name": "을지로3가", "lat": STATION[0], "lon": STATION[1]}


def raw(id, **more):
    return {
        "RSTR_ID": id,
        "RSTR_NM": f"식당{id}",
        "RSTR_RDNMADR": "서울특별시 중구 을지로 1",
        "RSTR_LNNO_ADRES": None,
        "RSTR_LA": "37.566",
        "RSTR_LO": "126.991",
        "BSNS_STATM_BZCND_NM": "한식",
        **more,
    }


def test_build_keeps_only_places_with_price_and_point():
    menus = [
        {"RSTR_ID": 1, "MENU_NM": "정식", "MENU_PRICE": 12000},
        {"RSTR_ID": 1, "MENU_NM": "콜라", "MENU_PRICE": 2000},
        {"RSTR_ID": 1, "MENU_NM": "오타", "MENU_PRICE": 1},
        {"RSTR_ID": 2, "MENU_NM": "정식", "MENU_PRICE": None},
        {"RSTR_ID": 3, "MENU_NM": "정식", "MENU_PRICE": 9000},
    ]
    hours = [
        {
            "RSTR_ID": 1,
            "BSNS_TM_CN": "11:00~21:00",
            "RESTDY_INFO_CN": "일요일",
            "CRCMF_LDMARK_NM": "을지로3가",
            "CRCMF_LDMARK_LA": "37.566",
            "CRCMF_LDMARK_LO": "126.991",
        }
    ]
    found, marks = places.build([raw(1), raw(2), raw(3, RSTR_LA=None)], hours, menus)
    assert [p["id"] for p in found] == [1]
    assert found[0]["price_won"] == 12000  # 콜라는 한 끼 값으로 보지 않는다
    assert found[0]["hours"] == "11:00~21:00 / 휴무 일요일"
    assert marks == [LANDMARK]


@pytest.mark.parametrize(
    ("area", "terms"),
    [
        ("서울 을지로 근처", ["을지로"]),
        ("홍대입구역", ["홍대입구역", "홍대입구"]),
        ("강남구 역삼동", ["역삼동", "강남구"]),
        ("서울", []),
        ("부산 중구", []),  # 서울 중구로 찾지 않는다
    ],
)
def test_area_terms(area, terms):
    assert places.area_terms(area) == terms


def test_find_uses_radius_budget_and_kind(session):
    rows = [
        restaurant(1, north=500),
        restaurant(2, north=100),
        restaurant(3, north=2000),  # 너무 멀다
        restaurant(4, price=50000),  # 예산을 넘는다
        restaurant(5, category="커피숍"),
        restaurant(6, "던킨 도넛", category=""),
        restaurant(7, price=4000),
    ]
    store.replace_places(session, rows, [LANDMARK])
    found = store.find_places(session, ["을지로"], 30000)
    assert [p.id for p in found] == [2, 1]
    # 역 이름이 아니면 주소로 찾는다
    assert {p.id for p in store.find_places(session, ["중구"], 30000)} == {1, 2, 3}
    assert store.find_places(session, ["제주"], 30000) == []
    assert store.find_places(session, ["%"], 30000) == []


def test_replace_removes_closed_places(session):
    store.replace_places(session, [restaurant(1), restaurant(2)], [LANDMARK])
    store.replace_places(session, [restaurant(2)], [])
    assert [p.id for p in store.find_places(session, ["을지로"], None)] == [2]


SAVED = {"종류": "맛집", "이름": "을지로 파스타", "주소": "서울 을지로"}


def ask(world, saved, most=3):
    """약속을 넣고 을지로, 3만 원으로 답한다. 목록에 있는 것은 모두 고른다."""
    store.replace_places(
        world.session,
        [restaurant(1), restaurant(2, north=300), restaurant(3, "만둣집", 200)],
        [LANDMARK],
    )

    def pick(text):
        count = len(text.split("목록:\n")[1].splitlines())
        picks = [{"number": n, "reason": "좋아요"} for n in range(1, count + 1)]
        return {"picks": picks[:most]}

    world.llm.answers["Picks"] = pick
    world.llm.answers["EventKind"] = lambda text: {
        "kind": "friend" if "민지" in text else "other"
    }
    world.sheet.table = saved
    start = (world.clock + timedelta(days=5)).replace(hour=19)
    world.calendar.add("meet", "민지 만나기", start, 2)
    world.desk.submit("organizer", {"scan": True})
    world.press(world.card(), "식사")
    world.press(world.card(), "적기", fields={"area": "을지로", "budget": "3만"})
    return world.card()


def test_sheet_comes_first_then_the_food_db(world):
    first = ask(world, [SAVED])
    text = "\n".join(first.lines)
    assert "을지로 파스타" in text and "음식관광" not in text

    world.press(first, "다시 추천")  # 시트에는 더 없다
    second = world.card()
    text = "\n".join(second.lines)
    assert "국수집" in text and "만둣집" in text and "을지로 파스타" not in text
    assert text.count("국수집 (") == 1  # 같은 이름은 가까운 곳 하나만
    assert "칼국수 9,000원" in text and "확인해 주세요" in text

    world.press(second, "2. 만둣집")
    world.press(world.card(), "캘린더에 넣기")
    assert world.calendar.items["meet"].title == "민지 만나기 · 만둣집"


def test_empty_sheet_goes_straight_to_the_food_db(world):
    assert "국수집" in "\n".join(ask(world, []).lines)
    assert "Search" not in [name for name, *_ in world.llm.asked]  # DB에 있으면 끝


def test_llm_may_refuse_every_place(world):
    assert "찾지 못했어요" in ask(world, [SAVED], most=0).title
    names = [name for name, *_ in world.llm.asked]
    assert names.count("Picks") == 2
    assert names[-1] == "Search"  # 시트와 DB 다음이 웹 검색
