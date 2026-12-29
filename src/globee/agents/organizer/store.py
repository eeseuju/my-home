"""정리 요정 테이블의 읽기와 쓰기."""

from datetime import date
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.organizer.models import (
    OrganizerCandidate,
    OrganizerInterest,
    OrganizerLandmark,
    OrganizerPlace,
    OrganizerPlan,
)
from globee.agents.organizer.places import RADIUS_M, Point, distance_m, is_meal
from globee.agents.organizer.rules import Interest

BATCH = 1000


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


def find_plan(session: Session, mine: UUID, source_key: str) -> OrganizerPlan | None:
    return session.scalar(
        select(OrganizerPlan)
        .filter_by(installation_id=mine, source_key=source_key)
        .execution_options(populate_existing=True)
    )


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
            select(OrganizerCandidate)
            .where(OrganizerCandidate.plan_id == plan_id)
            .order_by(OrganizerCandidate.round, OrganizerCandidate.seq)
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
    """하나만 고른 것으로 적는다. 전에 고른 것이 있으면 취소된다."""
    session.execute(
        update(OrganizerCandidate)
        .where(OrganizerCandidate.plan_id == plan_id)
        .values(
            selected=and_(
                OrganizerCandidate.round == round_, OrganizerCandidate.seq == seq
            )
        )
        .execution_options(synchronize_session=False)
    )


def selected(session: Session, plan_id: UUID) -> OrganizerCandidate | None:
    return session.scalar(
        select(OrganizerCandidate).filter_by(plan_id=plan_id, selected=True)
    )


def replace_places(session: Session, places: list[dict], landmarks: list[dict]) -> None:
    """식당을 통째로 바꾼다. 한 트랜잭션이라 실패하면 전의 것이 남는다."""
    session.execute(delete(OrganizerPlace))
    session.execute(delete(OrganizerLandmark))
    for model, rows in ((OrganizerPlace, places), (OrganizerLandmark, landmarks)):
        for at in range(0, len(rows), BATCH):
            session.execute(insert(model).values(rows[at : at + BATCH]))


def find_places(
    session: Session, terms: list[str], budget: int | None
) -> list[OrganizerPlace]:
    """동네에서 예산에 맞는 식당을 가까운 순서로.

    역이나 명소 이름이면 그 둘레 RADIUS_M 안을, 아니면 주소에 그 말이 든 곳을 찾는다.
    """
    for term in terms:
        centers = _centers(session, term)
        if centers:
            near = OrganizerPlace.lat, OrganizerPlace.lon
            lat, lon = RADIUS_M / 111_000, RADIUS_M / 87_000
            where = or_(
                *(
                    and_(
                        near[0].between(c[0] - lat, c[0] + lat),
                        near[1].between(c[1] - lon, c[1] + lon),
                    )
                    for c in centers
                )
            )
        else:
            where = or_(
                OrganizerPlace.address.contains(term, autoescape=True),
                OrganizerPlace.lot_address.contains(term, autoescape=True),
            )
        query = select(OrganizerPlace).where(where)
        if budget is not None:
            query = query.where(OrganizerPlace.price_won <= budget)
        found = [
            p
            for p in session.scalars(query)
            if is_meal(p.name, p.category, p.price_won)
        ]
        if not found:
            continue
        if not centers:  # 주소로 찾았으면 그 식당들의 한가운데를 기준으로 삼는다
            lats, lons = sorted(p.lat for p in found), sorted(p.lon for p in found)
            middle = len(found) // 2
            return sorted(
                found,
                key=lambda p: distance_m((p.lat, p.lon), (lats[middle], lons[middle])),
            )
        far = {p.id: min(distance_m((p.lat, p.lon), c) for c in centers) for p in found}
        found = [p for p in found if far[p.id] <= RADIUS_M]
        if found:
            return sorted(found, key=lambda p: (far[p.id], p.id))
    return []


def _centers(session: Session, term: str) -> list[Point]:
    """이름이 같은 역이나 명소. 없으면 그 말로 시작하는 곳(홍대 -> 홍대입구)."""
    for match in (
        OrganizerLandmark.name.in_([term, f"{term}역"]),
        OrganizerLandmark.name.startswith(term, autoescape=True),
    ):
        rows = session.scalars(select(OrganizerLandmark).where(match).limit(10)).all()
        if rows:
            return [(row.lat, row.lon) for row in rows]
    return []
