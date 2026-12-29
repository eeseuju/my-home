"""세 요정 시험에 쓰는 가짜 도구. 외부 API는 부르지 않는다."""

from contextlib import nullcontext
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from globee.adapters.google_calendar import Event
from globee.agents.calendar import CalendarAgent
from globee.agents.fridge import FridgeAgent
from globee.agents.organizer import OrganizerAgent
from globee.bot.desk import Desk
from globee.core.contract import Action
from globee.core.errors import LookupUnavailable, RejectedError
from globee.core.models import AgentInstallation, Workspace
from globee.core.runner import Runner

SEOUL = ZoneInfo("Asia/Seoul")


class FakeCalendar:
    def __init__(self):
        self.items: dict[str, Event] = {}
        self.old: dict[str, tuple[str, Event]] = {}  # 표식 -> (일정 ID, 고치기 전)
        self.made: dict[str, dict] = {}
        self.broken = False
        self.fail = {}  # "create"/"update"/"undo" -> 오류

    def add(self, id, title, start, hours=1, all_day=False):
        end = start + timedelta(days=1 if all_day else 0, hours=0 if all_day else hours)
        self.items[id] = Event(id, title, start, end, all_day)

    def events(self, start, end):
        if self.broken:
            raise LookupUnavailable
        found = [e for e in self.items.values() if e.end > start and e.start < end]
        return sorted(found, key=lambda e: e.start)

    def event(self, external_id):
        return self.items.get(external_id)

    def busy(self, start, end):
        return [(e.start, e.end) for e in self.events(start, end) if not e.all_day]

    def _check(self, name):
        if error := self.fail.get(name):
            raise error("비밀 원문")

    def create_event_action(self):
        def create(data, marker):
            self._check("create")
            self.made[marker] = data
            start = datetime.fromisoformat(data["start"])
            end = datetime.fromisoformat(data["end"])
            self.items[marker] = Event(marker, data["title"], start, end, False)
            return marker

        def undo(external_id):
            self._check("undo")
            self.items.pop(external_id)

        return Action(
            "calendar.create_event",
            create,
            undo,
            lambda i: i in self.items,
            lambda marker: marker if marker in self.items else None,
        )

    def update_event_action(self):
        def update(data, marker):
            self._check("update")
            old = self.items[data["event_id"]]
            self.old[marker] = (old.id, old)
            self.items[old.id] = Event(
                old.id,
                data["title"],
                datetime.fromisoformat(data["start"]),
                datetime.fromisoformat(data["end"]),
                old.all_day,
            )
            return marker

        def undo(marker):
            self._check("undo")
            event_id, old = self.old.pop(marker)
            self.items[event_id] = old

        return Action(
            "calendar.update_event",
            update,
            undo,
            lambda marker: marker in self.old,
            lambda marker: marker if marker in self.old else None,
        )


class FakeDiscord:
    def __init__(self):
        self.posts: dict[str, str] = {}
        self.fail = None
        self.tries = 0

    def __call__(self, name):
        return self

    def post_message_action(self):
        def post(data, marker):
            self.tries += 1
            if self.fail:
                raise self.fail("비밀 원문")
            self.posts[marker] = data["content"]
            return marker

        return Action(
            "discord.post_message",
            post,
            lambda i: self.posts.pop(i, None),
            lambda i: i in self.posts,
            lambda marker: marker if marker in self.posts else None,
        )


class FakeSheet:
    def __init__(self):
        self.table: list[dict] = []
        self.broken = False

    def rows(self, tab):
        if self.broken:
            raise LookupUnavailable
        return self.table


class FakeRecipes:
    """공공 레시피 DB. 재료 이름 -> 레시피 목록."""

    def __init__(self):
        self.table: dict[str, list[dict]] = {}
        self.asked: list[str] = []
        self.broken = False

    def search(self, ingredient):
        self.asked.append(ingredient)
        if self.broken:
            raise LookupUnavailable
        return self.table.get(ingredient, [])


class FakeLLM:
    """형식마다 미리 정한 답을 준다. 답이 함수면 물어본 글을 넣어 부른다."""

    def __init__(self):
        self.answers = {"EventKind": {"kind": "other"}, "Search": {"found": []}}
        self.asked = []

    def extract(
        self,
        instructions,
        user_text,
        schema,
        *,
        images=(),
        check=None,
        web_search=False,
    ):
        self.asked.append((schema.__name__, user_text, images))
        answer = self.answers[schema.__name__]
        if isinstance(answer, type) and issubclass(answer, Exception):
            raise answer("LLM 오류")
        parsed = schema(**(answer(user_text) if callable(answer) else answer))
        if check and (reason := check(parsed)):
            raise RejectedError(reason)
        return parsed


class World:
    """세 요정이 설치된 글로브 하나와 가짜 도구."""

    def __init__(self, session):
        self.session = session
        self.calendar, self.discord = FakeCalendar(), FakeDiscord()
        self.sheet, self.llm = FakeSheet(), FakeLLM()
        self.recipes = FakeRecipes()
        today = datetime.now(SEOUL).replace(hour=9, minute=0, second=0, microsecond=0)
        self.clock = today
        # 빈 주말 질문이 다른 시험에 섞이지 않게 주말을 채운다. 빈 주말 시험은 이것을 지운다
        for n in range(1, 16):
            day = (today + timedelta(days=n)).replace(hour=0)
            if day.weekday() == 5:
                self.calendar.add(f"busy{n}", "출장", day, all_day=True)
        db = lambda: nullcontext(session)  # noqa: E731
        now = lambda: self.clock  # noqa: E731
        agents = [
            CalendarAgent(lambda: self.calendar, self.discord, lambda: self.llm, db=db),
            OrganizerAgent(
                lambda: self.calendar,
                lambda: self.sheet,
                lambda: self.llm,
                db=db,
                interest_tab=lambda: "관심목록",
                now=now,
            ),
            FridgeAgent(
                lambda: self.sheet,
                self.discord,
                lambda: self.llm,
                db=db,
                now=now,
                recipes=lambda: self.recipes,
            ),
        ]
        self.runner = Runner(agents, db=db)
        globe = Workspace(owner_user_id="user-1", name="집")
        session.add(globe)
        session.flush()
        self.globe = globe.id
        self.ids = {}
        for agent in agents:
            row = AgentInstallation(workspace_id=globe.id, agent=agent.name)
            session.add(row)
            session.flush()
            self.ids[agent.name] = row.id
        self.desk = Desk(self.runner, globe.id, db=db)

    def cards(self):
        """새로 올라온 카드. 올린 것으로 적는다."""
        found = self.desk.pending()
        for prompt in found:
            self.desk.mark_posted(prompt.id)
        return found

    def card(self):
        """질문이나 승인 카드 하나. 결과 알림은 건너뛴다."""
        [prompt] = [p for p in self.cards() if p.buttons]
        return prompt

    def press(self, prompt, label, **more):
        [n] = [n for n, b in enumerate(prompt.buttons) if b["label"] == label]
        return self.desk.answer(prompt.id, n, "discord:1", **more)

    def pick(self, prompt, *names):
        return self.desk.answer(prompt.id, None, "discord:1", picks=list(names))


@pytest.fixture
def world(session):
    return World(session)
