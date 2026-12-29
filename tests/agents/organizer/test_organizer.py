"""정리 요정이 묻고, 추천하고, 캘린더 요정에게 맡기는 전체 흐름."""

import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update

from globee.agents.organizer import rules
from globee.agents.organizer.models import OrganizerPlan
from globee.core import words
from globee.core.errors import RetryableError
from globee.core.models import Approval, Run

SEOUL = ZoneInfo("Asia/Seoul")
SHEET = [
    {
        "종류": "맛집",
        "이름": "을지로 파스타",
        "주소": "서울 을지로",
        "링크": "https://a.kr/1",
    },
    {"종류": "맛집", "이름": "을지로 국수", "주소": "서울 을지로"},
    {"종류": "선물", "이름": "핸드크림", "가격": "3만"},
    {"종류": "전시", "이름": "빛 전시", "주소": "성수", "준비물": "편한 신발"},
    {"종류": "레시피", "이름": "계란찜"},
]


def in_days(world, n, hour=19):
    return (world.clock + timedelta(days=n)).replace(hour=hour)


def pick_first(text):
    """파스타집이 목록에 있으면 그것을, 없으면 첫 번째를 고른다."""
    lines = text.split("목록:\n")[1].splitlines()
    best = next((n for n, line in enumerate(lines, 1) if "파스타" in line), 1)
    return {"picks": [{"number": best, "reason": "저장해 둔 곳이에요"}]}


def quiet(world):
    """민지는 친구, 생일은 기념일, 나머지는 그 밖의 일정으로 분류한다."""
    world.llm.answers["EventKind"] = lambda text: {
        "kind": "friend"
        if "민지" in text
        else "anniversary"
        if "생일" in text
        else "other"
    }
    world.llm.answers["Picks"] = pick_first
    world.sheet.table = SHEET


def scan(world):
    return world.desk.submit("organizer", {"scan": True})


def test_friend_meal_ends_in_the_calendar(world):
    quiet(world)
    start = in_days(world, 10)
    world.calendar.add("meet", "민지 만나기", start, 2)
    scan(world)

    first = world.card()
    assert "민지 만나기" in first.title
    world.press(first, "식사")
    ask = world.card()
    assert "적어 주세요" in world.press(ask, "적기", fields={"area": "을지로"})
    assert world.press(ask, "적기", fields={"area": "을지로", "budget": "3만"}) == (
        "💌 답 받았어요!"
    )

    offer = world.card()
    assert "을지로 파스타" in offer.lines[0]
    assert (
        "핸드크림" not in world.llm.asked[-1][1]
    )  # 종류가 다르면 LLM에 보이지도 않는다
    world.press(offer, "1. 을지로 파스타")
    assert world.calendar.items["meet"].title == "민지 만나기"  # 아직 승인 전이다

    final = world.card()
    assert "일정 고치기" in final.title
    world.press(final, "캘린더에 넣기")
    changed = world.calendar.items["meet"]
    assert changed.title == "민지 만나기 · 을지로 파스타"
    assert changed.start == start
    [post] = world.discord.posts.values()
    assert "https://a.kr/1" in post


def test_reroll_hides_what_was_shown(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 10), 2)
    scan(world)
    world.press(world.card(), "식사")
    world.press(world.card(), "적기", fields={"area": "을지로", "budget": "3만"})
    world.press(world.card(), "다시 추천")

    second = world.card()
    assert "을지로 국수" in second.lines[0]
    world.press(second, "다시 추천")
    empty = world.card()
    assert "찾지 못했어요" in empty.title  # 시트도 웹 검색도 없으면 지어내지 않는다
    world.press(empty, "이번엔 그만할래요")
    scan(world)
    assert [p for p in world.cards() if p.buttons] == []


def test_gift_is_found_by_web_search_and_marked_only_after_it_is_ready(world):
    quiet(world)
    world.llm.answers["Search"] = {
        "found": [
            {  # 예산 5만을 넘으면 코드가 뺀다
                "title": "향수 세트",
                "place": "",
                "url": "https://shop.example/perfume",
                "price_won": 90000,
                "reason": "인기 상품이에요",
                "supplies": [],
            },
            {  # 링크가 이상하면 네이버 쇼핑 검색 링크로 바꾼다
                "title": "핸드크림",
                "place": "",
                "url": "javascript:alert(1)",
                "price_won": 30000,
                "reason": "겨울에 쓰기 좋아요",
                "supplies": [],
            },
            {  # 예산이 있는데 가격을 모르면(음수 포함) 그렇다고 적는다
                "title": "립밤",
                "place": "",
                "url": "",
                "price_won": -500,
                "reason": "무난해요",
                "supplies": [],
            },
        ]
    }
    day = in_days(world, 10, 0)
    world.calendar.add("bday", "엄마 생일", day, all_day=True)
    scan(world)
    world.press(world.card(), "준비할래요")
    world.press(world.card(), "적기", fields={"category": "뷰티", "budget": "5만"})

    offer = world.card()
    assert world.llm.asked[-1][0] == "Search"  # 선물은 시트를 보지 않는다
    assert "엄마" not in world.llm.asked[-1][1]  # 받는 사람 이름은 넘기지 않는다
    assert "향수 세트" not in " ".join(offer.lines)
    assert "웹 검색" in offer.lines[0]
    assert "가격 미확인" in offer.lines[1] and "가격 미확인" not in offer.lines[0]
    assert "-500" not in " ".join(offer.lines)
    world.press(offer, "1. 핸드크림")

    buy = world.card()
    hosts = {
        urlsplit(url).hostname
        for url in re.findall(r"https?://[^\s)>\]]+", " ".join(buy.lines))
    }
    assert hosts == {"search.shopping.naver.com"}
    assert world.calendar.items["bday"].title == "엄마 생일"
    world.press(buy, "선물 준비 완료")
    world.press(world.card(), "캘린더에 넣기")
    assert world.calendar.items["bday"].title == "엄마 생일 (🎁 선물 준비 완료)"
    assert world.calendar.items["bday"].all_day


def test_empty_weekend_becomes_a_new_event(world):
    # 날짜에 따라 결과가 달라지지 않게 목요일을 기준으로 한다.
    world.clock += timedelta(days=(3 - world.clock.weekday()) % 7)
    quiet(world)
    for key in [k for k in world.calendar.items if k.startswith("busy")]:
        del world.calendar.items[key]
    world.llm.answers["Picks"] = lambda text: {
        "picks": [{"number": 1, "reason": "전시예요"}]
    }
    world.sheet.table = [SHEET[3]]
    scan(world)
    cards = [p for p in world.cards() if p.buttons]
    assert cards and all("비어 있어요" in p.title for p in cards)
    world.press(cards[0], "외출")
    offer = next(p for p in world.cards() if p.buttons)
    world.press(offer, "1. 빛 전시")
    when = next(p for p in world.cards() if p.fields)
    assert "편한 신발" in " ".join(when.lines)
    fields = {"day": "일", "start": "25시", "hours": "2"}
    assert world.press(when, "적기", fields=fields).startswith("⚠️")
    world.press(when, "적기", fields={**fields, "start": "14:00"})
    final = next(p for p in world.cards() if "새 일정" in p.title)
    world.press(final, "캘린더에 넣기")
    [made] = world.calendar.made.values()
    assert made["title"] == "[모임] 빛 전시"
    assert datetime.fromisoformat(made["start"]).weekday() == 6


def test_home_activity_is_searched_on_the_web_when_the_sheet_is_empty(world):
    # 날짜에 따라 결과가 달라지지 않게 목요일을 기준으로 한다.
    world.clock += timedelta(days=(3 - world.clock.weekday()) % 7)
    quiet(world)
    for key in [k for k in world.calendar.items if k.startswith("busy")]:
        del world.calendar.items[key]
    world.sheet.table = []
    world.llm.answers["Search"] = {
        "found": [
            {
                "title": "종이 모빌",
                "place": "",
                "url": "",
                "price_won": None,
                "reason": "쉬워요",
                "supplies": ["색종이"],
            }
        ]
    }
    scan(world)
    world.press(next(p for p in world.cards() if p.buttons), "집에서")
    offer = next(p for p in world.cards() if p.buttons)
    assert "종이 모빌" in offer.lines[0]
    assert "웹 검색" in offer.lines[0]


def test_meal_uses_the_sheet_first_and_the_web_after_it_runs_out(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 10), 2)
    world.llm.answers["Search"] = {
        "found": [
            {
                "title": "을지로 냉면",
                "place": "서울 을지로",
                "url": "https://map.example/naengmyeon",
                "price_won": 15000,
                "reason": "을지로 노포예요",
                "supplies": [],
            }
        ]
    }
    scan(world)
    world.press(world.card(), "식사")
    world.press(world.card(), "적기", fields={"area": "을지로", "budget": "3만"})
    first = world.card()
    assert "을지로 파스타" in first.lines[0]  # 시트가 먼저다
    world.press(first, "다시 추천")
    second = world.card()
    assert "을지로 국수" in second.lines[0]
    world.press(second, "다시 추천")
    web = world.card()  # 시트를 다 보면 웹 검색
    assert "을지로 냉면" in web.lines[0]
    assert "을지로 파스타" in world.llm.asked[-1][1]  # 이미 본 것은 빼 달라고 한다


def test_web_search_failure_shows_the_empty_card(world):
    quiet(world)
    world.calendar.add("bday", "엄마 생일", in_days(world, 10, 0), all_day=True)
    world.llm.answers["Search"] = RetryableError
    scan(world)
    world.press(world.card(), "준비할래요")
    world.press(world.card(), "적기", fields={"category": "뷰티", "budget": "5만"})
    assert "찾지 못했어요" in world.card().title


def test_other_events_and_tagged_events_are_left_alone(world):
    quiet(world)
    world.calendar.add("work", "팀 회의", in_days(world, 10))
    world.calendar.add("gym", "[운동] 민지랑 하체", in_days(world, 9))
    scan(world)
    scan(world)
    assert world.cards() == []
    # 보통 일정은 한 번만 분류한다. 요정이 만든 일정은 LLM에 묻지도 않는다
    asked = [text for _, text, _ in world.llm.asked if text != "출장"]
    assert asked == ["팀 회의"]


def test_same_question_cannot_be_answered_twice(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 10), 2)
    scan(world)
    world.press(world.card(), "다른 계획")
    ask = world.card()
    world.press(ask, "적기", fields={"note": "한강 피크닉"})
    assert world.press(ask, "적기", fields={"note": "영화"}) in (
        "⚠️ 이미 지나간 질문이에요",
        "🔒 이미 끝난 카드예요",
    )
    world.press(world.card(), "캘린더에 넣기")
    assert world.calendar.items["meet"].title == "민지 만나기 · 한강 피크닉"


def test_llm_trouble_is_retried_the_next_day_only(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 9), 2)
    good = world.llm.answers["EventKind"]
    world.llm.answers["EventKind"] = RetryableError
    scan(world)
    scan(world)
    asked = [text for _, text, _ in world.llm.asked]
    assert asked.count("민지 만나기") == 1  # 같은 날 계속 부르지 않는다
    world.llm.answers["EventKind"] = good
    world.clock += timedelta(days=1)
    scan(world)
    assert any("민지 만나기" in p.title for p in world.cards())


@pytest.mark.parametrize(
    ("text", "won"),
    [
        ("30000", 30000),
        ("3만", 30000),
        ("3만5천원", 35000),
        ("1.5만", 15000),
        ("30,000원", 30000),
        ("", None),
        ("원", None),
        ("많이", None),
    ],
)
def test_parse_won(text, won):
    assert rules.parse_won(text) == won


def test_sheet_url_must_be_http():
    row = {"이름": "x", "링크": "javascript:alert(1)"}
    assert rules.read_interest(row).source_url == ""


@pytest.mark.parametrize("shift", range(7))
def test_ten_days_always_include_a_saturday(shift):
    today = date(2026, 12, 28) + timedelta(days=shift)
    days = rules.days_to_scan(today, 10)
    assert (days[0], days[-1]) == (today + timedelta(1), today + timedelta(10))
    assert any(day.weekday() == 5 for day in days)


def test_a_near_event_is_asked_only_once(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 2), 2)
    scan(world)
    assert "민지 만나기" in world.card().title
    world.clock += timedelta(days=1)
    scan(world)
    assert not [p for p in world.cards() if "민지" in p.title]


REAL = {
    "이름": "겨울 축제",
    "분류": "행사·장소",
    "위치/주소": "서울 용산구",
    "날짜·운영시간": "2027-01-01 ~ 2027-01-07, 10:30-22:00",
    "가격/메모": "입장료 15,000원",
    "인스타 링크": "https://www.instagram.com/reel/abc/",
    "상태": "가고 싶음",
}


def test_reads_the_columns_muse_really_writes():
    found = rules.read_interest(REAL)
    assert (found.kind, found.place) == ("outing", "서울 용산구")
    assert found.source_url == REAL["인스타 링크"]
    assert "15,000원" in found.note and "22:00" in found.note
    assert rules.read_interest({**REAL, "분류": "먹거리·장소"}).kind == "restaurant"
    assert rules.read_interest({**REAL, "상태": "다녀옴"}) is None


@pytest.mark.parametrize(
    ("day", "is_open"),
    [("2026-12-26", False), ("2026-12-31", True), ("2027-01-07", True)],
)
def test_event_period(day, is_open):
    first = date.fromisoformat(day)
    note = rules.read_interest(REAL).note
    assert rules.open_during(note, first, first + timedelta(days=1)) == is_open
    assert rules.open_during("매일 09:00-18:00", first, first)


def test_finished_event_and_removed_row_are_not_offered(world):
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 10), 2)
    old = {**REAL, "분류": "맛집", "날짜·운영시간": "2020-01-01 ~ 2020-01-07"}
    world.sheet.table = [old, SHEET[0], SHEET[1]]
    scan(world)
    world.press(world.card(), "식사")
    world.press(world.card(), "적기", fields={"area": "을지로", "budget": "3만"})
    assert "겨울 축제" not in world.llm.asked[-1][1]
    world.sheet.table = [old]  # 시트에서 지웠다
    world.press(world.card(), "다시 추천")
    assert "찾지 못했어요" in world.card().title


def test_scan_says_so_when_there_is_nothing_new(world):
    quiet(world)
    assert "새로 물어볼 일정이 없어요" in scan(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 3), 2)
    assert words.ACCEPTED in scan(world)
    world.cards()
    assert "새로 물어볼 일정이 없어요" in scan(world)


def test_scan_closes_an_expired_card_and_asks_again(world):
    """API 서버 없이 봇만 켜도 24시간 지난 카드가 멈춰 있지 않는다."""
    quiet(world)
    world.calendar.add("meet", "민지 만나기", in_days(world, 5), 2)
    scan(world)
    old = world.card()
    world.session.execute(
        update(Approval).values(expires_at=func.now() - timedelta(hours=1))
    )
    world.session.execute(update(Run).values(created_at=Run.created_at - timedelta(2)))
    assert words.ACCEPTED in scan(world)
    again = world.card()
    assert again.id != old.id and "민지 만나기" in again.title
    assert world.press(old, "식사") == words.CLOSED


# ---------- 선물: 다른 선물, 다음에 알림, 준비 안 하기 ----------


def gifts(world, days=5):
    """추천할 때마다 새 선물 하나를 찾는 웹 검색과 생일 일정."""
    quiet(world)
    count = iter(range(1, 100))
    world.llm.answers["Search"] = lambda text: {
        "found": [
            {
                "title": f"선물{next(count)}",
                "place": "",
                "url": "https://shop.example/a",
                "price_won": 10000,
                "reason": "좋아요",
                "supplies": [],
            }
        ]
    }
    world.calendar.add("bday", "엄마 생일", in_days(world, days, 0), all_day=True)
    scan(world)


def tell(world, category="향수"):
    world.press(world.card(), "적기", fields={"category": category, "budget": "5만"})


def labels(prompt):
    return [b["label"] for b in prompt.buttons]


def asks(world):
    return [p for p in world.cards() if p.buttons]


def plan_of(world):
    return world.session.scalar(
        select(OrganizerPlan).execution_options(populate_existing=True)
    )


def expire(world):
    """24시간이 지나도록 답하지 않은 것으로 만든다."""
    world.session.execute(
        update(Approval).values(expires_at=func.now() - timedelta(hours=1))
    )
    world.session.execute(update(Run).values(created_at=Run.created_at - timedelta(2)))


def test_a_chosen_gift_can_be_swapped(world):
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    world.press(world.card(), "1. 선물1")
    buy = world.card()
    assert labels(buy) == [
        "선물 준비 완료",
        "다른 선물 추천받기",
        "다음에 알림 받기",
        "선물 준비 안 하기",
    ]
    world.press(buy, "다른 선물 추천받기")

    offer = world.card()
    assert "선물2" in offer.lines[0]
    assert "이미 본 것: 선물1" in world.llm.asked[-1][1]
    assert "선물 종류: 향수" in world.llm.asked[-1][1]  # 조건은 그대로다
    world.press(offer, "1. 선물2")
    again = world.card()  # 같은 날 같은 단계여도 새 카드가 올라온다
    assert "선물2" in again.lines[0]
    world.press(again, "선물 준비 완료")
    world.press(world.card(), "캘린더에 넣기")
    assert world.calendar.items["bday"].title == "엄마 생일 (🎁 선물 준비 완료)"
    [post] = world.discord.posts.values()
    assert "선물2" in post and "선물1" not in post


def test_first_question_can_wait_and_comes_back(world):
    gifts(world)
    first = world.card()
    assert labels(first) == ["준비할래요", "다음에 알림 받기", "선물 준비 안 하기"]
    world.press(first, "다음에 알림 받기")
    scan(world)
    assert asks(world) == []  # 같은 날에는 다시 묻지 않는다

    world.clock += timedelta(days=1)
    scan(world)
    again = world.card()
    assert "엄마 생일" in again.title
    asked = [text for _, text, _ in world.llm.asked]
    assert asked.count("엄마 생일") == 1  # 종류는 다시 나누지 않는다
    world.press(again, "준비할래요")
    assert "적기" in labels(world.card())


def test_waiting_on_an_offer_shows_the_same_gifts(world):
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    offer = world.card()
    world.press(offer, "다음에 알림 받기")
    scan(world)
    assert asks(world) == []

    world.clock += timedelta(days=1)
    scan(world)
    again = world.card()
    assert again.lines[0] == offer.lines[0]
    assert [s for s, _, _ in world.llm.asked].count("Search") == 1
    world.press(again, "1. 선물1")
    assert "선물1" in world.card().lines[0]


def test_unanswered_offer_keeps_what_was_shown(world):
    """만료 뒤 새로 찾으면 화면과 저장이 달라져 다른 선물이 골라졌다."""
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    world.card()
    expire(world)
    scan(world)
    again = world.card()
    assert "선물1" in again.lines[0]
    world.press(again, "1. 선물1")
    assert "선물1" in world.card().lines[0]


def test_waiting_on_the_purchase_card_returns_at_nine(world):
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    world.press(world.card(), "1. 선물1")
    world.press(world.card(), "다음에 알림 받기")
    assert asks(world) == []
    world.clock += timedelta(days=1, minutes=-1)  # 다음 날 8시 59분
    assert asks(world) == []
    world.clock += timedelta(minutes=1)
    assert "선물1" in world.card().lines[0]


def test_unanswered_question_is_asked_every_morning_until_the_eve(world):
    gifts(world, days=3)
    world.press(world.card(), "준비할래요")
    old = world.card()
    assert asks(world) == []
    for _ in range(2):
        world.clock += timedelta(days=1)
        new = world.card()
        assert new.id != old.id
        assert world.press(old, "선물 준비 안 하기") == words.CLOSED
        old = new
    assert "다음에 알림 받기" not in labels(old)  # 전날에는 미룰 날이 없다
    world.clock += timedelta(days=1)  # 당일에는 새로 묻지 않고 전날 카드가 남는다
    assert asks(world) == []
    tell_old = {"category": "향수", "budget": "5만"}
    assert world.press(old, "적기", fields=tell_old) == "💌 답 받았어요!"


def test_unanswered_first_question_is_not_limited_to_three_times(world):
    gifts(world, days=10)
    for _ in range(5):
        assert "엄마 생일" in world.card().title
        expire(world)
        scan(world)
    assert "엄마 생일" in world.card().title


def test_no_reminder_on_the_day_itself(world):
    gifts(world, days=2)
    world.press(world.card(), "다음에 알림 받기")
    world.clock += timedelta(days=2)
    scan(world)
    assert asks(world) == []


@pytest.mark.parametrize("step", ["first", "terms", "offer", "buy"])
def test_no_gift_ends_it_at_every_step(world, step):
    gifts(world)
    card = world.card()
    if step != "first":
        world.press(card, "준비할래요")
        if step != "terms":
            tell(world)
            if step == "buy":
                world.press(world.card(), "1. 선물1")
        card = world.card()
    world.press(card, "선물 준비 안 하기")
    for _ in range(2):
        scan(world)
        assert asks(world) == []
        world.clock += timedelta(days=1)
    assert plan_of(world).status == "stopped"


def test_new_terms_are_asked_after_five_searches(world):
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    for _ in range(4):
        world.press(world.card(), "다른 선물 추천받기")
    last = world.card()
    assert "선물5" in last.lines[0]
    assert "다른 선물 추천받기" not in labels(last)
    world.press(last, "종류와 예산 다시 적기")
    tell(world, "주방용품")
    offer = world.card()  # 새 조건으로 다시 찾는다
    assert "선물6" in offer.lines[0]
    assert "주방용품" in world.llm.asked[-1][1]
    assert "다른 선물 추천받기" in labels(offer)


def test_swapping_after_the_last_search_asks_for_new_terms(world):
    gifts(world)
    world.press(world.card(), "준비할래요")
    tell(world)
    for _ in range(4):
        world.press(world.card(), "다른 선물 추천받기")
    world.press(world.card(), "1. 선물5")
    world.press(world.card(), "다른 선물 추천받기")
    assert "적기" in labels(world.card())


def test_no_gift_found_offers_other_ways(world):
    gifts(world)
    world.llm.answers["Search"] = {"found": []}
    world.press(world.card(), "준비할래요")
    tell(world)
    empty = world.card()
    assert "찾지 못했어요" in empty.title
    assert labels(empty) == [
        "다른 선물 추천받기",
        "종류와 예산 다시 적기",
        "다음에 알림 받기",
        "선물 준비 안 하기",
    ]


@pytest.mark.parametrize("change", ["removed", "moved"])
def test_reminder_stops_when_the_event_is_gone(world, change):
    gifts(world)
    world.press(world.card(), "다음에 알림 받기")
    world.calendar.items.pop("bday")
    if change == "moved":
        world.calendar.add("bday", "엄마 생일", in_days(world, 7, 0), all_day=True)
    world.clock += timedelta(days=1)
    scan(world)
    found = asks(world)
    assert len(found) == (1 if change == "moved" else 0)  # 옮긴 날로 한 번만 묻는다


def test_overview_tells_when_it_will_remind(world):
    gifts(world)
    world.press(world.card(), "다음에 알림 받기")
    tomorrow = world.clock + timedelta(days=1)
    [line] = world.runner.overview(world.ids["organizer"])
    assert f"{tomorrow:%m/%d}에 다시 알려 드려요" in line


def test_gift_plan_made_before_the_reminder_columns(world):
    """배포 전에 만든 계획과 카드도 이어서 쓴다."""
    gifts(world)
    world.press(world.card(), "준비할래요")
    world.session.execute(update(OrganizerPlan).values(remind_on=None))
    plan = plan_of(world)
    assert "적기" in labels(world.card())
    said = {"category": "향수", "budget": "5만"}
    world.runner.submit(
        world.ids["organizer"],
        {"question": f"plan:{plan.id}:asking", "answer": "written", "fields": said},
    )
    assert "선물1" in world.card().lines[0]
