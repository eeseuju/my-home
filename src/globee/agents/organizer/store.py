"""정리 요정 테이블의 읽기와 쓰기."""

from datetime import date
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.organizer.models import (
    OrganizerCandidate,
    OrganizerInterest,
    OrganizerPlan,
)
from globee.agents.organizer.rules import Interest


def save_interests(session: Session, mine: UUID, found: list[Interest]) -> None:
    for interest in found:
        values = vars(interest)
        session.execute(
            insert(OrganizerInterest)
            .values(installation_id=mine, **values)
            .on_conflict_do_update(
                index_elements=["installation_id", "sheet_key"],
                set_={**values, "synced_at": func.now()},
            )
        )


def list_interests(session: Session, mine: UUID) -> list[OrganizerInterest]:
    return list(
        session.scalars(
            select(OrganizerInterest)
            .where(OrganizerInterest.installation_id == mine)
            .order_by(OrganizerInterest.synced_at.desc(), OrganizerInterest.title)
        )
    )


def known_sources(session: Session, mine: UUID, keys: list[str]) -> set[str]:
    return set(
        session.scalars(
            select(OrganizerPlan.source_key).where(
                OrganizerPlan.installation_id == mine,
                OrganizerPlan.source_key.in_(keys),
            )
        )
    )


def open_plan(session: Session, mine: UUID, source_key: str, **values) -> None:
    session.execute(
        insert(OrganizerPlan)
        .values(installation_id=mine, source_key=source_key, **values)
        .on_conflict_do_nothing(index_elements=["installation_id", "source_key"])
    )


def list_plans(
    session: Session, mine: UUID, today: date, *statuses: str
) -> list[OrganizerPlan]:
    """아직 날짜가 지나지 않은 계획."""
    return list(
        session.scalars(
            select(OrganizerPlan)
            .where(
                OrganizerPlan.installation_id == mine,
                OrganizerPlan.status.in_(statuses),
                OrganizerPlan.target_date >= today,
            )
            .order_by(OrganizerPlan.target_date)
            .execution_options(populate_existing=True)
        )
    )


def get_plan(session: Session, mine: UUID, plan_id: UUID) -> OrganizerPlan | None:
    plan = session.get(OrganizerPlan, plan_id, populate_existing=True)
    return plan if plan is not None and plan.installation_id == mine else None


def move_plan(session: Session, plan_id: UUID, now: str, new: str, **values) -> bool:
    """지금 단계가 now일 때만 new로 옮긴다. 늦게 온 답이나 두 번 누른 답은 거짓."""
    changed = session.scalar(
        update(OrganizerPlan)
        .where(OrganizerPlan.id == plan_id, OrganizerPlan.status == now)
        .values(status=new, **values)
        .returning(OrganizerPlan.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None


def seen(session: Session, plan_id: UUID) -> list[OrganizerCandidate]:
    return list(
        session.scalars(
            select(OrganizerCandidate).where(OrganizerCandidate.plan_id == plan_id)
        )
    )


def save_candidates(
    session: Session, plan_id: UUID, round_: int, found: list[dict]
) -> None:
    for seq, candidate in enumerate(found, start=1):
        session.execute(
            insert(OrganizerCandidate)
            .values(plan_id=plan_id, round=round_, seq=seq, **candidate)
            .on_conflict_do_nothing(index_elements=["plan_id", "round", "seq"])
        )


def select_candidate(session: Session, plan_id: UUID, round_: int, seq: int) -> None:
    session.execute(
        update(OrganizerCandidate)
        .where(
            OrganizerCandidate.plan_id == plan_id,
            OrganizerCandidate.round == round_,
            OrganizerCandidate.seq == seq,
        )
        .values(selected=True)
        .execution_options(synchronize_session=False)
    )


def selected(session: Session, plan_id: UUID) -> OrganizerCandidate | None:
    return session.scalar(
        select(OrganizerCandidate).filter_by(plan_id=plan_id, selected=True)
    )
