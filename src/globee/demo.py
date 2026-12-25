"""터미널에서 접수부터 승인까지 해 보는 시연. 진짜 DB와 캘린더를 쓴다."""

import sys

from sqlalchemy import select

from globee.agents import AGENTS
from globee.core.contract import Question
from globee.core.db import open_checkpointer, transaction
from globee.core.errors import InvalidInput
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

    listing = runner.submit(installation, {"text": text})
    print("1. 접수:", listing)
    runs = runner.run_pending(installation)
    asked = questions_for(runner, installation, listing)
    if not runs and not asked:
        print("이미 처리한 글이에요. 글을 조금 바꿔서 다시 해 보세요.")
    show(runner, runs)
    while asked := questions_for(runner, installation, listing):
        answer_question(runner, installation, asked[0])
        show(runner, runner.run_pending(installation))


def questions_for(runner: Runner, installation, listing: str) -> list[Question]:
    """이번에 넣은 글의 질문만."""
    found = runner.questions(installation)
    return [q for q in found if q.id.startswith(f"{listing}:")]


def answer_question(runner: Runner, installation, question: Question) -> None:
    """질문을 보여 주고 답을 넣는다. 틀린 답이면 이유를 보여 주고 다시 묻는다."""
    # shortcut: fields와 picks는 보여 주지 않는다. 탐지견이 쓰게 되면 더한다
    options = list(question.options)
    print("\n❓", question.title)
    for line in question.lines:
        print("  ", line)
    for number, label in enumerate(question.options.values(), 1):
        print(f"   {number}) {label}")
    while True:
        answer = input("답 > ").strip()
        if answer.isdigit() and 0 < int(answer) <= len(options):
            answer = options[int(answer) - 1]
        payload = {"question": question.id, "answer": answer}
        try:
            runner.submit(installation, payload)
            return
        except InvalidInput as error:
            print("  ", error)


def show(runner: Runner, runs: list) -> None:
    """실행 결과를 보여 주고, 승인 대기면 승인을 받는다."""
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
