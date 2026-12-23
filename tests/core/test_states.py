import pytest

from globee.core.states import (
    InvalidTransition,
    RunStatus,
    check_transition,
    is_final,
)


def test_normal_path_is_allowed():
    path = [
        RunStatus.RECEIVED,
        RunStatus.VALIDATED,
        RunStatus.PLANNED,
        RunStatus.WAITING_APPROVAL,
        RunStatus.EXECUTING,
        RunStatus.SUCCEEDED,
    ]
    for now, new in zip(path, path[1:]):
        check_transition(now, new)


@pytest.mark.parametrize(
    "now", [s for s in RunStatus if s != RunStatus.WAITING_APPROVAL]
)
def test_execute_only_after_waiting_approval(now):
    with pytest.raises(InvalidTransition):
        check_transition(now, RunStatus.EXECUTING)


@pytest.mark.parametrize("now", [s for s in RunStatus if is_final(s)])
def test_final_status_never_changes(now):
    for new in RunStatus:
        with pytest.raises(InvalidTransition):
            check_transition(now, new)


def test_seven_final_statuses():
    assert sum(is_final(s) for s in RunStatus) == 7
