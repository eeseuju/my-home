"""터미널에서 접수부터 승인까지 해 보는 시연. 진짜 DB와 캘린더를 쓴다."""

import sys

from sqlalchemy import select

from globee.agents import AGENTS
from globee.core.db import open_checkpointer, transaction
from globee.core.log import setup_logging
from globee.core.models import AgentInstallation, Audit, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus
from globee.core.store import get_run
from globee.install import OWNER


def demo_installation(session):
    """시연용 글로브를 찾고, 없으면 만든다."""
    found = session.scalar(
        select(AgentInstallation.id)
        .join(Workspace, Workspace.id == AgentInstallation.workspace_id)
        .where(Workspace.owner_user_id == OWNER, AgentInstallation.agent == "dog")
    )
    if found:
        return found
    globe = Workspace(owner_user_id=OWNER, name="시연")
    session.add(globe)
    session.flush()
    installation = AgentInstallation(workspace_id=globe.id, agent="dog")
    session.add(installation)
    session.flush()
    return installation.id


def main(text: str) -> None:
    runner = Runner(AGENTS, checkpointer=open_checkpointer())
    with transaction() as session:
        installation = demo_installation(session)

    print("1. 접수:", runner.submit(installation, {"text": text}))
    runs = runner.run_pending(installation)
    if not runs:
        print("이미 처리한 글이에요. 글을 조금 바꿔서 다시 해 보세요.")
    for run_id in runs:
        with transaction() as session:
            run = get_run(session, run_id)
        if run and run.status != RunStatus.WAITING_APPROVAL:  # SKIPPED, FAILED
            print("\n2. 승인 없이 끝남:", run.status, " ".join(run.errors))
            continue
        card = runner.card(run_id)
        print("\n2. 승인 대기")
        print("  ", card["title"])
        for line in card["summary"] + card["planned"]:
            print("   -", line)

        answer = input(f"\n{card['approve_label']}: y / {card['reject_label']}: n > ")
        status = runner.decide(run_id, approved=answer.strip() == "y", by=OWNER)
        print("\n3. 결과:", status)

        with transaction() as session:
            run = get_run(session, run_id)
            print("   외부 ID:", run and run.external_ids or "없음")
            statuses = session.scalars(
                select(Audit.to_status)
                .where(Audit.run_id == run_id, Audit.event == "status")
                .order_by(Audit.id)
            )
            print("   감사로그:", " -> ".join(str(s) for s in statuses))


if __name__ == "__main__":
    # Git Bash에서 🔴를 출력하기 위해서다
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    setup_logging()
    if len(sys.argv) != 2:
        sys.exit('사용법: python -m globee.demo "매물 글"')
    main(sys.argv[1])
