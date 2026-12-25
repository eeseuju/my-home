"""동네 시세 보기."""

import json
from contextlib import nullcontext
from datetime import date, timedelta

import pytest

from globee.agents.dog import DogAgent, DogConfig
from globee.agents.dog.__main__ import main, show
from globee.agents.dog.market import find_dongs
from globee.bot.desk import Desk
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput, RetryableError
from globee.core.models import AgentInstallation, Workspace
from globee.core.runner import Runner

CTX = PlatformContext("", "", DogConfig())


def rent(
    deposit,
    monthly=0,
    area=49,
    days_ago=40,
    dong="천호동",
    kind="신규",
    jibun="999-9",
):
    day = date.today() - timedelta(days=days_ago)
    return {
        "dealYear": day.year,
        "dealMonth": day.month,
        "dealDay": day.day,
        "umdNm": dong,
        "jibun": jibun,
        "excluUseAr": area,
        "floor": 2,
        "deposit": f"{deposit:,}",
        "monthlyRent": monthly,
        "contractType": kind,
    }


@pytest.fixture
def view(session, public):
    agent = DogAgent(db=lambda: nullcontext(session), public=public.data)

    def _view(dong="천호동", house_type="빌라"):
        return agent.view(CTX, {"dong": dong, "house_type": house_type})

    return _view


def trade(public, price, **extra):
    return public.trade(price, umdNm="천호동", area=49, floor=3, **extra)


def lots(public, count, price=50000, deposit=35000):
    """건물 count곳에 매매와 전세가 하나씩."""
    public.trades = [trade(public, price, jibun=f"{n}-1") for n in range(count)]
    public.rents = [rent(deposit, jibun=f"{n}-1") for n in range(count)]


def test_sales_and_jeonse_are_summarised_without_lot(view, public):
    lots(public, 10)
    public.trades += [
        trade(public, 10, cdealType="O"),  # 해제
        trade(public, 10, dealingGbn="직거래"),
        public.trade(10, umdNm="성내동"),  # 다른 동
    ]
    public.rents += [
        rent(1000, monthly=50),  # 월세
        rent(10, kind="갱신"),
        rent(10, kind=""),
        rent(10, dong="성내동"),
    ]

    got = view()

    assert got["status"] == "ok" and got["dong"] == "서울특별시 강동구 천호동"
    assert (got["sale"]["count"], got["jeonse"]["count"]) == (10, 10)
    assert got["sale"]["per_m2"] == round(50000 / 49, 1)
    assert (got["jeonse_ratio"], got["ratio_lots"]) == (70.0, 10)
    assert got["ratio_text"] == "약 70% (건물 10곳 기준)"
    assert got["jeonse"]["recent"][0] == {
        "dong": "천호동",
        "area": 49,
        "floor": 2,
        "amount": 35000,
        "month": (date.today() - timedelta(days=40)).isoformat()[:7],
    }
    sent = json.dumps(got, ensure_ascii=False)
    for secret in ("0-1", "9-1", "jibun", "🔴", "🟡", "🟢"):
        assert secret not in sent
    assert len(got["notices"]) == 3


def test_fewer_than_ten_buildings_has_no_ratio(view, public):
    lots(public, 9)
    public.trades *= 3  # 거래가 많아도 건물이 적으면 내지 않는다

    got = view()

    assert got["jeonse_ratio"] is None and got["ratio_lots"] == 9
    assert got["ratio_text"] == "자료 부족 (견줄 수 있는 건물 9곳)"


def test_mixed_buildings_do_not_make_a_ratio(view, public):
    """싼 옛 건물은 매매만, 비싼 새 건물은 전세가 많아도 같은 건물끼리만 견준다."""
    lots(public, 10, price=50000, deposit=45000)
    public.trades += [trade(public, 10000, jibun=f"old-{n}") for n in range(30)]
    public.rents += [rent(90000, jibun=f"new-{n}") for n in range(30)]

    got = view()

    assert got["jeonse_ratio"] == 90.0 and got["ratio_lots"] == 10


def test_really_high_ratio_is_shown(view, public):
    lots(public, 10, price=30000, deposit=36000)

    assert view()["jeonse_ratio"] == 120.0


def test_only_similar_area_in_a_building_is_compared(view, public):
    lots(public, 10)
    public.trades += [
        public.trade(500000, umdNm="천호동", area=120, jibun=f"{n}-1")
        for n in range(10)
    ]

    assert view()["jeonse_ratio"] == 70.0


def test_nothing_reported_is_not_an_error(view, public):
    public.trades = public.rents = []

    got = view()

    assert got["sale"] == {"count": 0, "per_m2": None, "recent": []}
    assert got["ratio_text"] == "자료 부족 (견줄 수 있는 건물 0곳)"


def test_twelve_months_are_saved_and_read_once(view, public):
    public.rents = []
    view()
    assert len(public.calls) == 24
    assert len({month for _, month in public.calls}) == 12

    public.calls.clear()
    view()
    assert public.calls == []


def test_same_name_is_not_picked(view, public):
    got = view("신사동")

    assert got["status"] == "choose"
    assert got["candidates"] == [
        "서울특별시 은평구 신사동",
        "서울특별시 강남구 신사동",
    ]
    assert public.calls == []
    public.rents = []
    assert view(got["candidates"][1])["dong"] == "서울특별시 강남구 신사동"


def test_numbered_dong_is_only_offered(view, public):
    got = view("천호1동")

    assert got["status"] == "choose" and public.calls == []
    assert got["candidates"] == ["서울특별시 강동구 천호동"]


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("강동구 천호동", ["강동구 천호동"]),
        ("서울 강남구 신사동", ["강남구 신사동"]),
        ("종로1가", ["종로구 종로1가", "중구 종로1가"]),
        ("상계6·7동", ["노원구 상계동"]),
        ("부산 천호동", []),
        ("없는동", []),
    ],
)
def test_dong_is_found_by_name(text, names):
    found, _ = find_dongs(text)

    assert [f"{region.split()[-1]} {name}" for _, region, name in found] == names


@pytest.mark.parametrize(
    "query",
    [
        {},
        {"dong": "천호동"},
        {"dong": " ", "house_type": "빌라"},
        {"dong": "천호동", "house_type": "단독"},
        {"dong": "천호동", "house_type": "빌라 아파트"},
        {"dong": "없는동", "house_type": "빌라"},
        {"dong": "가" * 51, "house_type": "빌라"},
    ],
)
def test_bad_query_is_refused_with_fixed_text(public, query):
    agent = DogAgent(public=public.data)
    with pytest.raises(InvalidInput) as caught:
        agent.view(CTX, query)

    assert "없는동" not in str(caught.value) and public.calls == []


def test_outage_is_not_shown_as_no_data(view, public, monkeypatch):
    monkeypatch.setattr("globee.core.retry.time.sleep", lambda seconds: None)
    public.broken = public.response("", 503)

    with pytest.raises(RetryableError):
        view()


def test_terminal_output(view, public, capsys):
    lots(public, 10)

    show(view())
    show(view("신사동"))

    out = capsys.readouterr().out
    assert "전세가율: 약 70% (건물 10곳 기준)" in out and "49㎡ 2층  35,000만 원" in out
    assert "어느 동인지" in out


def test_cli_without_keys_says_so_briefly(monkeypatch):
    monkeypatch.delenv("DATA_GO_KR_SERVICE_KEY", raising=False)
    monkeypatch.setenv("JUSO_CONFM_KEY", "secret-juso-key")

    with pytest.raises(SystemExit) as stopped:
        main(["천호동", "빌라"])

    # 글자를 code로 주면 stderr에 찍고 1로 끝난다
    assert stopped.value.code.startswith("설정이 없어요")
    assert "secret-juso-key" not in stopped.value.code


def test_cli_lookup_trouble_hides_the_error(monkeypatch):
    def broken(self, ctx, query):
        raise RetryableError("secret-key 천호동 123-4")

    monkeypatch.setattr(DogAgent, "view", broken)

    with pytest.raises(SystemExit) as stopped:
        main(["천호동", "빌라"])

    assert stopped.value.code == "지금은 조회하지 못했어요. (RetryableError)"


@pytest.fixture
def command(session, public):
    """봇의 /시세가 부르는 창구."""

    def db():
        return nullcontext(session)

    globe = Workspace(owner_user_id="user-1", name="집")
    session.add(globe)
    session.flush()
    session.add(AgentInstallation(workspace_id=globe.id, agent="dog"))
    session.flush()
    agent = DogAgent(db=db, public=public.data)
    desk = Desk(Runner([agent], db=db), globe.id, db=db)
    return lambda dong="천호동": "\n".join(desk.market(dong, "빌라"))


def test_command_shows_summary_without_lot(command, public):
    lots(public, 10)
    said = command()
    assert "서울특별시 강동구 천호동 빌라" in said
    assert "매매 10건" in said and "35,000만원" in said
    assert "전세가율: 약 70%" in said and "판정에는 쓰지 않아요" in said
    assert "9-1" not in said and len(said) < 1900


def test_command_says_when_there_is_nothing_or_no_dong(command, public):
    public.trades = public.rents = []
    assert "이 기간에 신고된 거래가 없어요" in command()
    assert command("없는동").startswith("⚠️")


def test_command_says_when_lookup_fails(command, public, monkeypatch):
    def fail(*args, **kwargs):
        raise RetryableError("공공데이터 오류")

    monkeypatch.setattr("globee.adapters.public_data.PublicData.trades", fail)
    assert command().startswith("지금은 실거래를 조회할 수 없어요")
