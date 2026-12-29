"""번역 요정 테이블의 읽기와 쓰기."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from globee.agents.translator.models import TranslatorJob
from globee.core.models import AgentInstallation

ASKING = ("found", "asking", "failed", "done")
ENDED = ("failed", "done", "closed")


def known_mails(session: Session, mine: UUID, mail_ids: list[str]) -> set[str]:
    return set(
        session.scalars(
            select(TranslatorJob.mail_id).where(
                TranslatorJob.installation_id == mine,
                TranslatorJob.mail_id.in_(mail_ids),
            )
        )
    )


def asked_links(session: Session, mine: UUID) -> set[str]:
    """이미 카드로 물은 링크. 답장에 옛 링크가 딸려 와도 다시 묻지 않는다."""
    rows = session.scalars(
        select(TranslatorJob.links).where(TranslatorJob.installation_id == mine)
    )
    return {link for links in rows for link in links}


def add(session: Session, mine: UUID, mail_id: str, status: str, **values) -> None:
    session.execute(
        insert(TranslatorJob)
        .values(installation_id=mine, mail_id=mail_id, status=status, **values)
        .on_conflict_do_nothing(index_elements=["installation_id", "mail_id"])
    )


def get(session: Session, mine: UUID, job_id: UUID) -> TranslatorJob | None:
    return session.scalar(
        select(TranslatorJob).where(
            TranslatorJob.id == job_id, TranslatorJob.installation_id == mine
        )
    )


def listed(session: Session, mine: UUID, *statuses: str) -> list[TranslatorJob]:
    return list(
        session.scalars(
            select(TranslatorJob)
            .where(
                TranslatorJob.installation_id == mine,
                TranslatorJob.status.in_(statuses),
            )
            .order_by(TranslatorJob.created_at)
        )
    )


def recent(session: Session, mine: UUID, limit: int = 50) -> list[TranslatorJob]:
    return list(
        session.scalars(
            select(TranslatorJob)
            .where(
                TranslatorJob.installation_id == mine,
                TranslatorJob.status.in_(("queued", "working", "asking", *ENDED)),
            )
            .order_by(TranslatorJob.updated_at.desc())
            .limit(limit)
        )
    )


def move(session: Session, job_id: UUID, old: str, new: str, **values) -> bool:
    """지금 상태가 old일 때만 바꾼다. 두 번 눌러도 한 번만 바뀐다."""
    changed = session.execute(
        update(TranslatorJob)
        .where(TranslatorJob.id == job_id, TranslatorJob.status == old)
        .values(status=new, updated_at=func.now(), **values)
        .returning(TranslatorJob.id)
    )
    return changed.first() is not None


def note(session: Session, job_id: UUID, **values) -> None:
    session.execute(
        update(TranslatorJob)
        .where(TranslatorJob.id == job_id)
        .values(updated_at=func.now(), **values)
    )


def installed(session: Session) -> list[tuple[UUID, UUID, dict]]:
    """켜 둔 번역 요정의 (설치, 글로브, 설정)."""
    rows = session.execute(
        select(
            AgentInstallation.id,
            AgentInstallation.workspace_id,
            AgentInstallation.config,
        ).where(AgentInstallation.agent == "translator", AgentInstallation.enabled)
    )
    return [(mine, globe, config) for mine, globe, config in rows]


def closed_before(
    session: Session, installation: UUID, when: datetime
) -> list[TranslatorJob]:
    """끝난 지 오래된 일."""
    query = select(TranslatorJob).where(
        TranslatorJob.installation_id == installation,
        TranslatorJob.status == "closed",
        TranslatorJob.updated_at < when,
    )
    return list(session.scalars(query))


def take(session: Session) -> tuple[TranslatorJob, UUID] | None:
    """가장 오래 기다린 일을 하나 맡는다. (일, 글로브)"""
    row = session.execute(
        select(TranslatorJob, AgentInstallation.workspace_id)
        .join(AgentInstallation, AgentInstallation.id == TranslatorJob.installation_id)
        .where(TranslatorJob.status == "queued", AgentInstallation.enabled)
        .order_by(TranslatorJob.updated_at)
        .limit(1)
        .with_for_update(of=TranslatorJob, skip_locked=True)
    ).first()
    if row is None:
        return None
    job, globe = row
    job.status, job.step, job.error = "working", "시작하는 중", ""
    session.flush()
    return job, globe


def requeue_stopped(session: Session) -> None:
    """작업 프로그램이 꺼지면서 멈춘 일을 다시 줄에 세운다. 끝낸 단계는 건너뛴다."""
    session.execute(
        update(TranslatorJob)
        .where(TranslatorJob.status == "working")
        .values(status="queued")
    )
