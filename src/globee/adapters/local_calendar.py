"""캘린더를 연결하지 않은 글로브의 캘린더. 구글 대신 우리 DB에 적는다.

에이전트가 쓰는 GoogleCalendar의 부분만 같은 이름과 뜻으로 둔다.
"""

from datetime import datetime, time
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from globee.adapters.google_calendar import SEOUL, Event, EventOverlap, event_id
from globee.core.connections import Database
from globee.core.contract import Action
from globee.core.errors import RejectedError
from globee.core.models import LocalEvent


class LocalCalendar:
    def __init__(self, db: Database, workspace_id: UUID) -> None:
        self.db, self.workspace_id = db, workspace_id

    def event(self, external_id: str) -> Event | None:
        with self.db() as session:
            row = session.get(LocalEvent, (self.workspace_id, external_id))
            return None if row is None else _event(row)

    def events(self, start: datetime, end: datetime) -> list[Event]:
        with self.db() as session:
            rows = session.scalars(
                select(LocalEvent)
                .where(
                    LocalEvent.workspace_id == self.workspace_id,
                    LocalEvent.starts_at < end,
                    LocalEvent.ends_at > start,
                )
                .order_by(LocalEvent.starts_at)
            )
            return [_event(row) for row in rows]

    def busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        return [(e.start, e.end) for e in self.events(start, end) if e.busy]

    def create(self, data: dict, marker: str) -> str:
        """data: title, start, end, description(선택), allow_overlap(선택)"""
        external_id = event_id(marker)
        if self.event(external_id):
            return external_id
        all_day = len(data["start"]) == 10
        start, end = _moment(data["start"]), _moment(data["end"])
        if not all_day and not data.get("allow_overlap"):
            # 같은 요청이 그 사이에 넣은 일정은 겹침으로 보지 않는다
            if any(e.busy and e.id != external_id for e in self.events(start, end)):
                raise EventOverlap("그 시간에 이미 다른 일정이 있습니다")
        with self.db() as session:
            session.execute(
                insert(LocalEvent)
                .values(
                    workspace_id=self.workspace_id,
                    id=external_id,
                    title=data["title"],
                    description=data.get("description", ""),
                    starts_at=start,
                    ends_at=end,
                    all_day=all_day,
                )
                .on_conflict_do_nothing()  # 같은 ID면 이미 만든 것이다
            )
        return external_id

    def delete(self, external_id: str) -> None:
        with self.db() as session:
            session.execute(
                delete(LocalEvent).where(
                    LocalEvent.workspace_id == self.workspace_id,
                    LocalEvent.id == external_id,
                )
            )

    def find(self, marker: str) -> str | None:
        external_id = event_id(marker)
        return external_id if self.event(external_id) else None

    def update(self, data: dict, marker: str) -> str:
        """data: event_id, title, start, end, allow_overlap(선택). "일정 ID|표식"을 준다."""
        target = data["event_id"]
        start, end = _moment(data["start"]), _moment(data["end"])
        external_id = f"{target}|{marker}"
        with self.db() as session:
            row = session.get(LocalEvent, (self.workspace_id, target))
            if row is None:
                raise RejectedError("고칠 일정이 없습니다")
            if row.updated_by == marker:
                return external_id
            moved = (start, end) != (row.starts_at, row.ends_at)
            if moved and row.all_day:
                raise RejectedError("종일 일정은 제목만 고칩니다")
            if moved and not data.get("allow_overlap"):
                if any(e.id != target and e.busy for e in self.events(start, end)):
                    raise EventOverlap("그 시간에 이미 다른 일정이 있습니다")
            row.previous = {
                "title": row.title,
                "start": row.starts_at.isoformat(),
                "end": row.ends_at.isoformat(),
                "updated_by": row.updated_by,
            }
            row.title, row.starts_at, row.ends_at = data["title"], start, end
            row.updated_by = marker
        return external_id

    def restore(self, external_id: str) -> None:
        target, marker = external_id.split("|", 1)
        with self.db() as session:
            row = session.get(LocalEvent, (self.workspace_id, target))
            if row is None or row.previous is None:
                return
            if row.updated_by != marker:
                if row.previous["updated_by"] == marker:
                    raise RejectedError("다른 실행이 고친 일정이라 덮어쓰지 않습니다")
                return
            before = row.previous
            row.title, row.updated_by = before["title"], before["updated_by"]
            row.starts_at = datetime.fromisoformat(before["start"])
            row.ends_at = datetime.fromisoformat(before["end"])
            row.previous = None

    def is_updated(self, external_id: str) -> bool:
        target, marker = external_id.split("|", 1)
        with self.db() as session:
            row = session.get(LocalEvent, (self.workspace_id, target))
            if row is None:
                return False
            return marker in (row.updated_by, (row.previous or {}).get("updated_by"))

    def find_updated(self, marker: str) -> str | None:
        with self.db() as session:
            found = session.scalar(
                select(LocalEvent.id).filter_by(
                    workspace_id=self.workspace_id, updated_by=marker
                )
            )
        return f"{found}|{marker}" if found else None

    def create_event_action(self) -> Action:
        return Action(
            name="calendar.create_event",
            do=self.create,
            undo=self.delete,
            verify=lambda external_id: self.event(external_id) is not None,
            find_existing=self.find,
        )

    def update_event_action(self) -> Action:
        return Action(
            name="calendar.update_event",
            do=self.update,
            undo=self.restore,
            verify=self.is_updated,
            find_existing=self.find_updated,
        )


def _moment(value: str) -> datetime:
    """날짜만 있으면 서울의 0시. 시간대가 없으면 서울."""
    if len(value) == 10:
        return datetime.combine(datetime.fromisoformat(value), time(), SEOUL)
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=SEOUL)


def _event(row: LocalEvent) -> Event:
    return Event(
        id=row.id,
        title=row.title,
        start=row.starts_at.astimezone(SEOUL),
        end=row.ends_at.astimezone(SEOUL),
        all_day=row.all_day,
        busy=not row.all_day,
    )
