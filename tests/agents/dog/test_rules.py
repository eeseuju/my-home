from datetime import date, datetime, timedelta

import pytest

from globee.agents.dog.rules import (
    CAUTION,
    CLEAR,
    DANGER,
    SEOUL,
    UNKNOWN,
    amounts,
    building_use,
    check_info,
    combine,
    comparables,
    dong_address,
    hide_phones,
    judge_ratio,
    keep_grounded,
    listing_key,
    pick_lot,
    skip_reason,
    split_address,
    visit_time,
)
from globee.agents.dog.schema import ListingInfo

TEXT = "OO동 123-4 OO빌라 3층 투룸, 전용 49㎡, 전세 2억 9천"


@pytest.mark.parametrize(
    ("deposit", "scope", "grade"),
    [
        (5800, "lot", CLEAR),  # 범위 위쪽 69.9%
        (5810, "lot", CAUTION),  # 점은 58%지만 범위 위쪽이 70%
        (6999, "lot", CAUTION),
        (7000, "lot", CAUTION),
        (7999, "lot", CAUTION),
        (8000, "lot", DANGER),
        (3000, "dong", CAUTION),  # 같은 동 시세로는 🟢를 주지 않는다
        (8000, "dong", DANGER),
    ],
)
def test_grade_changes_exactly_at_the_line(deposit, scope, grade):
    assert judge_ratio(deposit, 10000, scope)[0] == grade


def test_ratio_has_a_range_and_rounding_does_not_change_grade():
    assert judge_ratio(79999, 100000, "lot")[:4] == (CAUTION, 80.0, 68.4, 96.4)
    assert judge_ratio(5000, 10000, "dong")[1:4] == (50.0, 38.2, 72.5)


RECEIVED = date(2026, 12, 24)


def deal(price=10000, jibun="1", area=50.0, built=2000, days=60, **extra):
    day = (RECEIVED - timedelta(days=days)).isoformat()
    base = dict(day=day, dong="d", jibun=jibun, area=area, price=price, built=built)
    return base | dict(direct=False, cancelled=False) | extra


def find(trades, house_type="연립다세대", built=2000):
    return comparables(trades, RECEIVED, house_type, "d", "1", 50.0, built)


def test_cancelled_direct_old_and_future_trades_are_not_used():
    bad = [
        deal(cancelled=True),
        deal(direct=True),
        deal(days=731),
        deal(days=-1),
        deal(dong="other"),
    ]
    assert find(bad) == ([], None)
    assert find([*bad, deal(days=730)]) == ([200.0], "lot")


def test_villa_uses_same_lot_first_then_similar_buildings_in_dong():
    near = [deal(jibun="2", built=y) for y in (1995, 2000, 2005)]
    assert find([deal(area=60.0, price=12000), *near]) == ([200.0], "lot")
    assert find([deal(area=61.0), *near]) == ([200.0] * 3, "dong")
    assert find(near[:2]) == ([], None)
    assert find([*near[:2], deal(jibun="2", built=2006)]) == ([], None)
    assert find([*near[:2], deal(jibun="2", area=56.0)]) == ([], None)
    assert find(near, built=None) == ([], None)


@pytest.mark.parametrize("house_type", ["아파트", "오피스텔"])
def test_apartment_needs_three_on_the_same_lot(house_type):
    lot = [deal(area=55.0)] * 3
    assert find(lot, house_type)[1] == "lot"
    assert find(lot[:2] + [deal(jibun="2")] * 5, house_type) == ([], None)
    assert find([deal(area=56.0)] * 3, house_type) == ([], None)


@pytest.mark.parametrize(
    ("address", "found"),
    [
        ("서울 강동구 천호동 331-18", ("331-18", "lot", False)),
        ("성산동123-4번지", ("123-4", "lot", False)),
        ("OO읍 OO리 산 12-3", ("12-3", "lot", True)),
        ("월드컵북로12길 3", ("3", "road", False)),
        ("서울 마포구 성산동", None),
        ("역삼1동", None),
        ("월드컵북로12길", None),
    ],
)
def test_split_address(address, found):
    assert split_address(address) == found


def test_address_must_point_to_one_lot():
    lot = dict(admCd="1", mtYn="0", lnbrMnnm="12", lnbrSlno="0")
    lot |= dict(buldMnnm="7", buldSlno="0")
    other = lot | dict(admCd="2")
    assert pick_lot("OO동 12", [lot, lot | dict(buldMnnm="9")], 2)
    assert pick_lot("OO로 7", [lot], 1) == lot
    assert pick_lot("OO동 12", [lot, other], 2) is None
    assert pick_lot("OO동 1", [lot], 1) is None  # 검색이 다른 번지를 돌려줬다
    assert pick_lot("OO동 산 12", [lot], 1) is None
    assert pick_lot("OO동 12", [lot], 200) is None  # 다 받지 못했다


def test_spaces_do_not_make_new_listing():
    assert listing_key("전세 2억\n 투룸") == listing_key("전세2억 투룸")
    assert listing_key("전세 2억") != listing_key("전세 3억")


@pytest.mark.parametrize(
    ("now", "visit"),
    [
        ("2026-12-23T12:00", "2026-12-26T11:00"),  # 수요일 -> 이번 토요일
        ("2026-12-25T11:00", "2026-12-26T11:00"),  # 딱 24시간 뒤
        ("2026-12-25T11:01", "2027-01-02T11:00"),  # 24시간이 안 남으면 다음 주
        ("2026-12-26T09:00", "2027-01-02T11:00"),  # 토요일 당일 -> 다음 주
    ],
)
def test_default_visit_is_saturday(now, visit):
    at = datetime.fromisoformat(now).replace(tzinfo=SEOUL)
    expected = datetime.fromisoformat(visit).replace(tzinfo=SEOUL)
    assert visit_time(at, None) == expected


@pytest.mark.parametrize(
    "text",
    ["2억 9천", "2억9,000", "2.9억", "29,000만", "2억 9천만원", "290,000,000원"],
)
def test_amounts_are_read_in_manwon(text):
    assert amounts(f"전세 {text}, 3층") == {29000}


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("전용 49㎡, 123-4번지, 3층", set()),
        ("2억 49㎡", {20000}),
        ("9천만", {9000}),
        ("2억 500만", {20500}),
        ("관리비 5천원", set()),
    ],
)
def test_other_numbers(text, found):
    assert amounts(text) == found


@pytest.mark.parametrize(
    "change",
    [
        {"deposit_manwon": 30000},  # 글에 없는 보증금
        {"address": "OO동 999"},  # 지어낸 번지
        {"address": "OO동 123"},  # 번지의 일부
        {"address": "XX동 123-4"},
        {"address": "OO빌라"},
        {"area_m2": 4},
        {"area_m2": 501},
        {"floor": 101},
        {"monthly_rent_manwon": -1},
        {"building_name": "XX타워"},
    ],
)
def test_wrong_reading_is_refused(change):
    good = {"address": "OO동 123-4", "deposit_manwon": 29000, "area_m2": 49}
    assert check_info(TEXT, ListingInfo(**good)) is None
    reason = check_info(TEXT, ListingInfo(**good | change))
    assert reason
    assert "123-4" not in reason and "OO" not in reason


def test_monthly_rent_without_units_is_skipped_not_refused():
    info = ListingInfo(address="OO동", deposit_manwon=1000, monthly_rent_manwon=50)
    assert check_info("OO동 원룸 1000/50", info) is None
    assert "월세" in (skip_reason(info) or "")


def test_phones_are_hidden():
    text = "010-1234-5678 01012345678 02-123-4567, 전세 29,000만, OO동 123-4"
    assert hide_phones(text) == (
        "(전화번호) (전화번호) (전화번호), 전세 29,000만, OO동 123-4"
    )


@pytest.mark.parametrize(
    ("address", "short"),
    [
        ("서울 마포구 성산동 123-4", "서울 마포구 성산동"),
        ("OO동123-4", "OO동"),
        ("마포구 월드컵북로 12", "마포구 월드컵북로"),
        ("123-4 천호동", "천호동"),
        ("산 12 천호동", "천호동"),
        ("123번지 천호동 4", "천호동"),
        ("123-4천호동", "천호동"),
        ("123천호동", "천호동"),
        ("산12천호동", "천호동"),
        ("123천호1동", "천호1동"),
        ("12화도읍", "화도읍"),
        ("12일동면", "일동면"),
        ("123천호리", "천호리"),
        ("천호1리 5", "천호1리"),
        ("12번길 3", "12번길"),
        ("천호1동 5", "천호1동"),
        ("성수2가1동 5", "성수2가1동"),
        ("101동", "101동"),
        ("서울 123-4, 천호동", "서울 천호동"),
        ("천호대로123길 4", "천호대로123길"),
        ("123길 4", "123길"),
        ("종로1가 5", "종로1가"),
    ],
)
def test_calendar_address_has_no_lot_number(address, short):
    assert dong_address(address) == short


@pytest.mark.parametrize(
    "address",
    [
        "서울 마포구 성산동 123-4",
        "서울특별시 마포구 월드컵북로 12",
        "월드컵북로12길 3",
        "성산동123-4",
        "OO읍 OO리 산 12-3",
        "경기 성남시 분당구 정자동 12번지",
    ],
)
def test_normal_address_is_accepted(address):
    info = ListingInfo(address=address, deposit_manwon=29000)
    assert check_info(f"{address} 전세 2억 9천", info) is None


@pytest.mark.parametrize(
    "phone",
    ["010/1234/5678", "010_1234_5678", "+82-10-1234-5678", "(02) 123-4567"],
)
def test_other_phone_shapes_are_hidden(phone):
    keep = "전세 29,000만, 123-4, 전용 49.5m2, 1000/50"
    assert hide_phones(f"{keep} {phone}") == f"{keep} (전화번호)"


def test_hundreds_after_cheon_are_read():
    assert amounts("2억 9천500") == {29500}


@pytest.mark.parametrize(
    "text",
    [
        "2억 1234세대",
        "2억 1000호",
        "2억 1000동",
        "2억 9000원",
        "2억 1234층",
        "2억 1234번지",
    ],
)
def test_following_number_is_not_part_of_amount(text):
    assert amounts(text) == {20000}


@pytest.mark.parametrize("text", ["2억 9,000만원", "2억9,000 원룸", "2억 9000 동향"])
def test_following_word_does_not_cut_amount(text):
    assert amounts(text) == {29000}


@pytest.mark.parametrize("text", ["전세 29,000", "보증금: 29000", "전세금29000"])
def test_bare_amount_after_keyword(text):
    assert amounts(text) == {29000}


@pytest.mark.parametrize(
    "text",
    ["전세 3층", "전세 49㎡", "전세 2023년", "전세 101동", "전세 123-4", "매매 29000"],
)
def test_bare_number_is_not_amount(text):
    assert amounts(text) == set()


@pytest.mark.parametrize(
    "text",
    ["9" * 310 + "억", "9" * 4500 + "만", "9" * 400 + "원", "전세 " + "9" * 400],
)
def test_huge_number_is_ignored(text):
    assert amounts(text) == set()


@pytest.mark.parametrize("text", [TEXT, "3월 2일 입주, 월드컵역, 전세 2억 9천"])
def test_made_up_rent_is_refused(text):
    info = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(text, info)


@pytest.mark.parametrize(
    "text",
    [
        "1000/50",
        "반전세 1억",
        "월세 50",
        "보증금 1000 월 50",
        "보증금 1000에 50",
        "1억에 50",
        "500만원에 30",
        "전세 1000 50 시세 저렴",
    ],
)
def test_real_rent_is_accepted(text):
    info = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(f"OO동 {text}", info) is None


@pytest.mark.parametrize(
    ("text", "manwon"),
    [
        ("전세 2억 9,000 3층", 29000),
        ("전세 2억9000 49㎡", 29000),
        ("전세 2억 9천500 3층", 29500),
        ("전세 29,000 3층", 29000),
        ("전세 29,000\n3층", 29000),
    ],
)
def test_number_after_a_space_does_not_hide_amount(text, manwon):
    assert amounts(text) == {manwon}


@pytest.mark.parametrize(
    "text",
    [
        "보증금 1000-50",
        "보증금 1000 - 50",
        "전세 1000~50",
        "보증금 1000 50",
        "보증금 1000만-50만",
    ],
)
def test_deposit_and_rent_pair_is_a_rent_mark(text):
    info = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(f"OO동 {text}", info) is None


@pytest.mark.parametrize(
    "text",
    [
        "성산동 123-4 전세 29,000",
        "전세 29,000 3층",
        "전세 29,000 49㎡",
        "전세 29,000 49.5㎡",
        "전세 29,000~30,000",
        "전세 29,000 12시 이후 연락",
        "전세 29,000만원에 3층",
    ],
)
def test_other_numbers_are_not_rent(text):
    made_up = ListingInfo(address="성산동", monthly_rent_manwon=50)
    assert check_info(f"성산동 {text}", made_up)
    assert check_info(f"성산동 {text}", ListingInfo(address="성산동")) is None


@pytest.mark.parametrize("text", ["보증금 1000~50", "보증금 1000만-50만"])
def test_rent_pair_is_not_accepted_as_jeonse(text):
    read = ListingInfo(address="OO동", deposit_manwon=1000)
    assert check_info(f"OO동 {text}", read)


@pytest.mark.parametrize(
    ("text", "area"),
    [
        ("전용 49㎡", 49),
        ("전용면적: 약 49.5m2", 49.5),
        ("전용 49.9제곱미터", 49.9),
        ("49㎡(전용)", 49),
        ("전용면적(㎡): 49.5", 49.5),
        ("전용 15평", 49.59),
        ("공급 84㎡ / 전용 59㎡", 59),
        ("전용 15평(49㎡)", 49),
    ],
)
def test_written_exclusive_area_is_kept(text, area):
    assert keep_grounded(text, ListingInfo(area_m2=area)).area_m2 == area


@pytest.mark.parametrize("text", ["공급 84㎡ / 전용 59㎡", "84㎡ 전용 59㎡"])
def test_supply_area_is_replaced_by_written_exclusive_area(text):
    assert keep_grounded(text, ListingInfo(area_m2=84)).area_m2 == 59


@pytest.mark.parametrize(
    ("text", "area"),
    [
        ("투룸 전세", 49),  # 지어낸 값
        ("공급 84㎡", 84),
        ("투룸 49㎡", 49),  # 어느 면적인지 모른다
        ("15평 원룸", 49.59),
    ],
)
def test_other_area_is_emptied(text, area):
    assert keep_grounded(text, ListingInfo(area_m2=area)).area_m2 is None


@pytest.mark.parametrize(
    ("text", "floor"),
    [
        ("3층", 3),
        ("3F", 3),
        ("지하 1층", -1),
        ("B1층", -1),
        ("반지하", -1),
        ("3/5층", 3),
    ],
)
def test_written_floor_is_kept(text, floor):
    assert keep_grounded(text, ListingInfo(floor=floor)).floor == floor


@pytest.mark.parametrize(
    ("text", "floor"), [("301호", 3), ("지하 2층", 2), ("고층", 10), ("3/5층", 5)]
)
def test_unwritten_floor_is_emptied(text, floor):
    assert keep_grounded(text, ListingInfo(floor=floor)).floor is None


@pytest.mark.parametrize(
    ("text", "house"),
    [
        ("OO빌라", "연립다세대"),
        ("다세대주택", "연립다세대"),
        ("OO아파트", "아파트"),
        ("오피스 텔", "오피스텔"),
        ("다가구", "단독다가구"),
    ],
)
def test_written_house_type_is_kept(text, house):
    assert keep_grounded(text, ListingInfo(house_type=house)).house_type == house


def test_unwritten_house_type_becomes_unknown():
    info = ListingInfo(house_type="아파트")
    assert keep_grounded("OO래미안 투룸", info).house_type == "모름"


@pytest.mark.parametrize(
    "text",
    [
        "매매 3억, 전세 2억 9천",
        "매매가: 3억 / 전세 2억 9천",
        "시세 약 3억, 전세 2억 9천",
        "융자금 3억 전세 2억 9천",
        "근저당 설정 3억, 전세 2억 9천",
        "대출 3억, 전세 2억 9천",
        "권리금 3억, 전세 2억 9천",
    ],
)
def test_other_money_is_not_deposit(text):
    assert amounts(text) == {29000}
    assert check_info(text, ListingInfo(deposit_manwon=30000))


@pytest.mark.parametrize(
    "text",
    [
        "전세 2억 9천",
        "전세 시세 2억 9천",
        "전세대출 가능 2억 9천",
        "융자 없음 2억 9천",
        "매매/전세 2억 9천",
        "시세보다 저렴 2억 9천",
    ],
)
def test_normal_deposit_is_not_blocked(text):
    assert check_info(text, ListingInfo(deposit_manwon=29000)) is None


@pytest.mark.parametrize("text", ["입주 3/1", "입주일: 12/15 협의", "3/1부터 입주"])
def test_move_in_date_is_not_rent(text):
    made_up = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(f"OO동 {text}", made_up)


@pytest.mark.parametrize(
    "text", ["1000/50 입주 3/1", "입주 가능 1000/50", "1000/50입주"]
)
def test_rent_next_to_move_in_is_still_rent(text):
    info = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(f"OO동 {text}", info) is None


@pytest.mark.parametrize(
    ("text", "manwon"),
    [
        ("2억 500", 20500),
        ("2억500", 20500),
        ("2억 5백", 20500),
        ("2억 4750", 24750),
        ("2억4천500", 24500),
        ("2억 4,750만", 24750),
        ("2억 4,750만 원", 24750),
        ("2억 301호", 20000),
        ("2억 3층", 20000),
        ("2억 59㎡", 20000),
        ("2억 2025년 입주", 20000),
        ("2억 2025.03 입주", 20000),
        ("2억 25평", 20000),
        ("2억 100% 대출", 20000),
        ("2억 3룸", 20000),
        ("2억 3/1 입주", 20000),
        ("2억 반지하", 20000),
        ("2억 천호동", 20000),
        ("2억 대출 가능", 20000),
        ("2억, 3층", 20000),
        ("2억 여성 전용", 20000),
    ],
)
def test_amount_after_eok_is_read_whole(text, manwon):
    assert amounts(f"전세 {text}") == {manwon}
    assert check_info(f"전세 {text}", ListingInfo(deposit_manwon=manwon)) is None


@pytest.mark.parametrize(
    "text",
    [
        "2억 50",
        "2억 반",
        "이억하고 4천",
        "이억 4천",
        "2억하고 4천",
        "2억+500",
        "2억 + 500",
        "2억 하고도 5백",
        "2억 오천",
        "2억 4천 오백",
        "2억 4천 50",
        "2억 조금 넘게",
        "2억이 넘어요",
        "2억 그리고 500",
        "2억, 500",
        "2억 천오백",
        "2억 천만원",
        "2억 반이에요",
        "2억대",
        "2억 중반",
        "2억여원",
        "2억 남짓",
        "2억원 플러스 3천",
    ],
)
def test_partly_readable_amount_is_not_used(text):
    listing = f"전세 {text}"
    assert amounts(listing) == set()
    # LLM이 무엇을 읽었든 실패시키지 않고 비운다
    for read in (4000, 20000):
        info = ListingInfo(deposit_manwon=read)
        assert check_info(listing, info) is None
        assert keep_grounded(listing, info).deposit_manwon is None


def test_monthly_rent_after_eok_is_still_rent():
    for text in ("전세 2억 월 50", "보증금 2억/50", "보증금 2억에 50"):
        info = ListingInfo(address="OO동", monthly_rent_manwon=50)
        assert check_info(f"OO동 {text}", info) is None


def _dong(purpose, etc="", main=True):
    return {"purpose": purpose, "etc": etc, "main": main, "built": None}


@pytest.mark.parametrize(
    ("dongs", "use"),
    [
        ([_dong("단독주택", "다가구주택")], "ok"),
        ([_dong("공동주택", "아파트")], "ok"),
        ([_dong("공동주택", "")], "ok"),
        ([_dong("공동주택", "도시형생활주택(단지형다세대) 8세대, 필로티주차장")], "ok"),
        ([_dong("공동주택", "다세대주택 및 근린생활시설")], "mixed"),
        ([_dong("단독주택", "점포주택")], "mixed"),
        ([_dong("공동주택", "다세대주택, 고시원")], "mixed"),
        ([_dong("업무시설", "업무시설(오피스텔)")], "officetel"),
        ([_dong("업무시설", "사무소")], "nonhousing"),
        ([_dong("제2종근린생활시설", "다세대주택")], "nonhousing"),
        ([_dong("숙박시설")], "nonhousing"),
        ([_dong(" ", "다세대주택")], "unknown"),
        ([], "unknown"),
        ([_dong("공동주택", main=False)], "unknown"),
        ([_dong("공동주택"), _dong("제1종근린생활시설", main=False)], "ok"),
        ([_dong("공동주택"), _dong("제1종근린생활시설")], "unknown"),
        ([_dong("공동주택"), _dong("")], "unknown"),
        ([_dong("공동주택"), _dong("공동주택", "근린생활시설")], "mixed"),
    ],
)
def test_building_use(dongs, use):
    assert building_use(dongs) == use


def test_only_housing_with_clear_price_is_clear():
    uses = ("ok", "mixed", "officetel", "nonhousing", "unknown")
    grades = (DANGER, CAUTION, CLEAR, UNKNOWN)
    clear = [(g, u) for g in grades for u in uses if combine(g, u) == CLEAR]
    assert clear == [(CLEAR, "ok")]


@pytest.mark.parametrize(
    "etc",
    [  # 강동구 실제 대장에서 본 값
        "단독주택",
        "주택",
        "다세대주택",
        "공동주택(다세대주택)",
        "공동주택(아파트)",
        "다가구용단독주택(5)",
        "다가구용 단독주택(6가구)",
        "단독주택(다가구-5)",
        "단독주택(다중주택)",
        "연립주택(16세대)",
        "도시형생활주택(단지형다세대)",
        "공동주택(도시형생활주택_원룸다세대)",
        "도시형생활주택-단지형다세대주택",
        "공동주택다세대주택(도시형생활주택단지형-10세대)",
        "다세대(도시형생활주택)",
    ],
)
def test_home_only_use(etc):
    assert building_use([_dong("공동주택", etc)]) == "ok"


@pytest.mark.parametrize(
    "etc",
    [
        "다가구주택외1",
        "단독주택 외2",
        "근린생활시설, 주택",
        "점포, 주택",
        "종교시설(사찰), 주택",
        "다세대주택 및 근린생활시설",
        "1층카페",
        "지하노래방",
        "2층학원",
        "비주거",
        "비주택",
        "주택외시설",
        "가구점",
        "주차장, 1층상점",
    ],
)
def test_other_use_in_home_building(etc):
    assert building_use([_dong("공동주택", etc)]) == "mixed"


def test_office_with_rooms_is_not_housing():
    assert building_use([_dong("업무시설", "업무시설,다중주택")]) == "nonhousing"


@pytest.mark.parametrize(
    ("text", "deposit"),
    [
        ("전세 3000-45", 3000),
        ("보증금 3,000만원 ~ 45", 3000),
        ("보증금 3000/45", 3000),
    ],
)
def test_deposit_before_rent_is_kept(text, deposit):
    read = ListingInfo(deposit_manwon=deposit, monthly_rent_manwon=45)
    assert keep_grounded(text, read).deposit_manwon == deposit


@pytest.mark.parametrize(
    ("deposit", "rent"), [(4000, 45), (45, 45), (3000, None), (3000, 0)]
)
def test_dash_does_not_ground_other_deposits(deposit, rent):
    read = ListingInfo(deposit_manwon=deposit, monthly_rent_manwon=rent)
    assert keep_grounded("전세 3000-45", read).deposit_manwon is None


@pytest.mark.parametrize("text", ["36.5㎡ / 3층", "36.5m2/3층", "36㎡ / 3층"])
def test_floor_after_square_meters_is_kept(text):
    assert keep_grounded(text, ListingInfo(floor=3)).floor == 3
    assert keep_grounded(text, ListingInfo(floor=2)).floor is None


@pytest.mark.parametrize(
    "text",
    [
        "전용 36.5㎡ / 3층",
        "36.5m2/3/5층",
        "3/5층",
        "3/100층",
        "투룸 / 지하 1층",
        "24평 / 남향",
    ],
)
def test_separator_slash_is_not_rent(text):
    listing = f"OO동 전세 2억, {text}"
    info = ListingInfo(address="OO동", monthly_rent_manwon=50)
    assert check_info(listing, info) is not None


@pytest.mark.parametrize(
    "text",
    ["3000/45", "3000/45 / 3층", "3000/45/3층", "36.5㎡ / 1000/50", "500 / 30, 3/5층"],
)
def test_slash_rent_is_still_rent(text):
    info = ListingInfo(address="OO동", monthly_rent_manwon=45)
    assert check_info(f"OO동 {text}", info) is None
