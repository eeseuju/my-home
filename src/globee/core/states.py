"""실행 상태와 갈 수 있는 다음 상태."""

from enum import StrEnum


class RunStatus(StrEnum):
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    PLANNED = "PLANNED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    COMPENSATING = "COMPENSATING"
    # 아래는 끝난 상태
    SUCCEEDED = "SUCCEEDED"
    SKIPPED = "SKIPPED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"
    COMPENSATED = "COMPENSATED"
    MANUAL_REQUIRED = "MANUAL_REQUIRED"


S = RunStatus

NEXT: dict[RunStatus, set[RunStatus]] = {
    S.RECEIVED: {S.VALIDATED, S.FAILED},
    S.VALIDATED: {S.PLANNED, S.SKIPPED, S.FAILED},
    S.PLANNED: {S.WAITING_APPROVAL, S.SKIPPED, S.FAILED},
    S.WAITING_APPROVAL: {S.EXECUTING, S.REJECTED, S.EXPIRED},
    S.EXECUTING: {S.SUCCEEDED, S.FAILED, S.COMPENSATING, S.MANUAL_REQUIRED},
    S.COMPENSATING: {S.COMPENSATED, S.MANUAL_REQUIRED},
}


class InvalidTransition(Exception):
    """갈 수 없는 상태로 바꾸려고 하는 경우."""


def is_final(status: RunStatus) -> bool:
    return status not in NEXT


def check_transition(now: RunStatus, new: RunStatus) -> None:
    if new not in NEXT.get(now, set()):
        raise InvalidTransition(f"{now} -> {new}")
