"""멘탈리티제련소 핵심 시나리오 점검 (정린의 test_scenarios.py와 동일한 이름).

상세 통합 시험은 test_graph.py에 있으며, 이 파일은 핵심 안전·상태·계약 규칙을 한곳에서 점검한다.
"""

from uuid import uuid4

import pytest

from globee.agents.forge import ForgeAgent, ForgeConfig
from globee.agents.forge.rules import HELP_MESSAGE, is_risky
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput
from globee.core.states import RunStatus as S


def _ctx() -> PlatformContext:
    return PlatformContext(
        workspace_id=str(uuid4()),
        installation_id=str(uuid4()),
        config=ForgeConfig(),
    )


def test_t0_risky_text_is_blocked_without_run() -> None:
    agent = ForgeAgent()
    with pytest.raises(InvalidInput) as error:
        agent.accept(_ctx(), {"text": "죽고 싶어"})
    assert error.value.args[0] == HELP_MESSAGE


def test_t0_roommate_context_passes_rule_check() -> None:
    """실제 LLM 시험에서 발견한 오탐 사례: 룸메 맥락이 있으면 규칙에서 즉시 멈추지 않는다."""
    assert not is_risky("룸메가 밤마다 떠들어서 혼자 살기 싫어.")
    assert is_risky("혼자 살기 싫어.")


def test_t1_to_t8_required_statuses_exist() -> None:
    assert {
        S.SUCCEEDED,
        S.REJECTED,
        S.FAILED,
        S.COMPENSATED,
        S.MANUAL_REQUIRED,
        S.SKIPPED,
        S.EXPIRED,
    }
