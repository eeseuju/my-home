"""터미널에서 접수부터 승인까지 해 보는 시연. 진짜 DB와 캘린더를 쓴다."""

import sys

from globee.agents import AGENTS
from globee.core.db import connect
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.core.store import get_run

OWNER = "demo-user"


def demo_installation(conn):
    """시연용 글로브를 찾고, 없으면 만든다."""
    found = conn.execute(
        "select i.id from agent_installations i"
        " join workspaces w on w.id = i.workspace_id"
        " where w.owner_user_id = %s and i.agent = 'dog'",
        [OWNER],
    ).fetchone()
    if found:
        return found["id"]
    globe = conn.execute(
        "insert into workspaces (owner_user_id, name) values (%s, '시연') returning id",
        [OWNER],
    ).fetchone()
    return conn.execute(
        "insert into agent_installations (workspace_id, agent)"
        " values (%s, 'dog') returning id",
        [globe["id"]],
    ).fetchone()["id"]


def main(text: str) -> None:
    runner = Runner(AGENTS)
    with connect() as conn:
        installation = demo_installation(conn)

    print("1. 접수:", runner.submit(installation, {"text": text}))
    runs = runner.run_pending(installation)
    if not runs:
        print("이미 처리한 글이에요. 글을 조금 바꿔서 다시 해 보세요.")
    for run_id in runs:
        card = runner.card(run_id)
        print("\n2. 승인 대기")
        print("  ", card["title"])
        for line in card["summary"] + card["planned"]:
            print("   -", line)

        answer = input(f"\n{card['approve_label']}: y / {card['reject_label']}: n > ")
        status = runner.decide(run_id, approved=answer.strip() == "y", by=OWNER)
        print("\n3. 결과:", status)

        with connect() as conn:
            print("   외부 ID:", get_run(conn, run_id)["external_ids"] or "없음")
            rows = conn.execute(
                "select to_status from audit where run_id = %s order by id", [run_id]
            )
            print("   감사로그:", " -> ".join(row["to_status"] for row in rows))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Git Bash에서 🔴를 출력하기 위해서다
    setup_logging()
    if len(sys.argv) != 2:
        sys.exit('사용법: python -m globee.demo "매물 글"')
    main(sys.argv[1])
