from datetime import date, timedelta

import pytest

from globee.agents.workout.rules import Nudge, decide, pick_part, week_start

# 2026-12-21(월) ~ 12-27(일) 한 주를 기준으로 시험한다
MON, TUE, WED, THU, FRI, SAT, SUN = (date(2026, 12, d) for d in range(21, 28))
INSTALLED = date(2026, 11, 30)
SPLIT = ["상체", "하체", "유산소"]


@pytest.mark.parametrize("started_on", [MON, THU, FRI, SUN])
def test_week_starts_when_workout_is_activated(started_on):
    assert week_start(started_on, started_on) == started_on
    assert week_start(started_on + timedelta(days=6), started_on) == started_on
    assert week_start(
        started_on + timedelta(days=7), started_on
    ) == started_on + timedelta(days=7)


def test_early_behind_rule_cannot_send_during_first_three_days():
    assert decide(FRI, [MON, TUE], weekly_goal=7, active_from=THU) == Nudge.NONE
    assert decide(SAT, [MON, TUE], weekly_goal=7, active_from=THU) == Nudge.NONE
    assert decide(SUN, [MON, TUE], weekly_goal=7, active_from=THU) == Nudge.GAP


def test_new_week_starts_without_carrying_over_the_goal():
    assert (
        decide(THU + timedelta(days=7), [FRI, SAT, SUN], weekly_goal=2, active_from=THU)
        == Nudge.GAP
    )


def test_worked_out_yesterday_is_quiet():
    assert decide(WED, [TUE], weekly_goal=3, active_from=INSTALLED) == Nudge.NONE


@pytest.mark.parametrize(("last", "expected"), [(TUE, Nudge.NONE), (MON, Nudge.GAP)])
def test_gap_starts_on_the_third_day(last, expected):
    # 목요일 기준: 화요일이면 2일, 월요일이면 3일
    assert decide(THU, [last], weekly_goal=3, active_from=INSTALLED) == expected


@pytest.mark.parametrize(("goal", "expected"), [(3, Nudge.NONE), (4, Nudge.GAP)])
def test_weekly_goal_wins_over_gap(goal, expected):
    # 월·화·수 하고 일요일까지 4일 쉼. 목표를 채웠으면 조용히 있는다
    result = decide(SUN, [MON, TUE, WED], weekly_goal=goal, active_from=INSTALLED)
    assert result == expected


def test_sunday_with_two_of_three_is_behind():
    assert decide(SUN, [FRI, SAT], weekly_goal=3, active_from=INSTALLED) == Nudge.BEHIND


@pytest.mark.parametrize(
    ("today", "done", "expected"),
    [
        (FRI, THU, Nudge.NONE),  # 남은 2회 < 남은 3일 (금·토·일)
        (SAT, FRI, Nudge.BEHIND),  # 남은 2회 ≥ 남은 2일 (토·일)
    ],
)
def test_behind_starts_when_every_day_left_is_needed(today, done, expected):
    assert decide(today, [done], weekly_goal=3, active_from=INSTALLED) == expected


@pytest.mark.parametrize(("today", "expected"), [(WED, Nudge.NONE), (THU, Nudge.GAP)])
def test_no_records_counts_from_install_day(today, expected):
    assert decide(today, [], weekly_goal=3, active_from=MON) == expected


def test_same_day_records_count_once():
    # 두 번 세면 목표 2회를 채워 none이 되지만, 하루로 세면 일요일에 1회가 남는다
    assert decide(SUN, [SAT, SAT], weekly_goal=2, active_from=INSTALLED) == Nudge.BEHIND


def test_last_week_does_not_count_for_this_week():
    last_week = [date(2026, 12, 19), date(2026, 12, 20)]
    result = decide(SUN, [*last_week, SAT], weekly_goal=3, active_from=INSTALLED)
    assert result == Nudge.BEHIND


def test_gap_wins_over_behind():
    # 일요일 0/3회라 BEHIND도 맞지만, 지난주 금요일부터 9일 쉬었으니 GAP이 먼저
    last_friday = date(2026, 12, 18)
    result = decide(SUN, [last_friday], weekly_goal=3, active_from=INSTALLED)
    assert result == Nudge.GAP


def test_decide_ignores_future_records():
    # 목요일 기준으로 다시 볼 때 토요일 기록은 아직 없는 기록. 월요일부터 3일 공백
    result = decide(THU, [MON, SAT], weekly_goal=3, active_from=INSTALLED)
    assert result == Nudge.GAP


@pytest.mark.parametrize(
    ("today", "done"),
    [
        (SUN, [SAT, SUN]),  # 1회 남고 오늘뿐이지만, 오늘 이미 해서 더 채울 수 없음
        (SAT, [SAT]),  # 2회 남아 빠듯해도, 오늘 또 하자고 하지 않음
    ],
)
def test_quiet_when_already_worked_out_today(today, done):
    assert decide(today, done, weekly_goal=3, active_from=INSTALLED) == Nudge.NONE


def test_zero_goal_is_always_quiet():
    assert decide(SUN, [], weekly_goal=0, active_from=INSTALLED) == Nudge.NONE


def test_pick_first_part_not_done_this_week():
    assert pick_part(WED, [(MON, "상체")], SPLIT) == "하체"


def test_pick_first_in_split_when_no_records():
    assert pick_part(WED, [], SPLIT) == "상체"


def test_part_done_only_last_week_counts_as_not_done():
    sessions = [(date(2026, 12, 18), "상체"), (MON, "하체")]
    assert pick_part(WED, sessions, SPLIT) == "상체"


def test_pick_oldest_when_all_done_this_week():
    sessions = [(TUE, "상체"), (MON, "하체"), (WED, "유산소")]
    assert pick_part(THU, sessions, SPLIT) == "하체"


def test_same_part_twice_uses_latest_day():
    # 상체는 월·목에 해서 마지막이 목요일. 가장 오래된 건 화요일 하체
    sessions = [(MON, "상체"), (TUE, "하체"), (WED, "유산소"), (THU, "상체")]
    assert pick_part(FRI, sessions, SPLIT) == "하체"


def test_tie_follows_split_order():
    sessions = [(MON, "유산소"), (MON, "하체"), (MON, "상체")]
    assert pick_part(TUE, sessions, SPLIT) == "상체"


def test_pick_part_ignores_future_records():
    # 수요일 기준으로 다시 볼 때 금요일 하체는 아직 안 한 것
    sessions = [(MON, "상체"), (FRI, "하체")]
    assert pick_part(WED, sessions, SPLIT) == "하체"
