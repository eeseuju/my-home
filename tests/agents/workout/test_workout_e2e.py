"""운동 UI가 사용하는 API에서 실제 HTTP 어댑터까지 이어지는 격리 시험."""

import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from requests import Session
from sqlalchemy import select

from globee.adapters.discord import Discord
from globee.adapters.google_calendar import GoogleCalendar
from globee.adapters.open_meteo import SlotForecast
from globee.agents.workout import WorkoutAgent
from globee.agents.workout.models import WorkoutLog, WorkoutSessionItem
from globee.agents.workout.seed_exercises import save
from globee.core import words
from globee.core.api import create_app
from globee.core.auth import fixed_token
from globee.core.models import AgentInstallation, Outbox, Workspace
from globee.core.runner import Runner
from globee.core.states import RunStatus as S
from globee.web.workout import router
from tests.fairies_world import FakeLLM

NOW = datetime(2026, 12, 24, 6, 30, tzinfo=ZoneInfo("Asia/Seoul"))


@pytest.fixture
def endpoints():
    events, posts, notifications = {}, {}, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body):
            content = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            path = urlsplit(self.path).path
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if path == "/freeBusy":
                self.reply(200, {"calendars": {"exercise-test": {"busy": []}}})
            elif path == "/calendars/exercise-test/events":
                events[data["id"]] = {**data, "status": "confirmed"}
                self.reply(200, events[data["id"]])
            elif path == "/webhooks/1/test":
                # 같은 웹훅에서 받으므로 게시 경로가 아니라 메시지 내용으로 구분한다.
                content = data["content"]
                if content.startswith("🏋️"):
                    message_id = str(len(posts) + 2)
                    posts[message_id] = {"id": message_id, "content": content}
                    self.reply(200, posts[message_id])
                else:
                    notifications.append(content)
                    self.reply(200, {"id": "1"})
            else:
                self.reply(404, {})

        def do_GET(self):
            path = urlsplit(self.path).path
            ID = path.rsplit("/", 1)[-1]
            found = posts.get(ID) if "/messages/" in path else events.get(ID)
            self.reply(200 if found else 404, found or {})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", events, posts, notifications
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_workout_record_answer_and_one_scheduled_approval(
    session, endpoints, monkeypatch
):
    origin, events, posts, notifications = endpoints
    monkeypatch.setattr("globee.adapters.google_calendar.API", origin)
    db = lambda: nullcontext(session)  # noqa: E731
    session.add(Workspace(owner_user_id="owner-test", name="운동 테스트"))
    session.flush()
    workspace = session.scalar(select(Workspace.id))
    save(
        session,
        [
            {
                "exercise_id": 1,
                "name_en": "Bench Press",
                "aliases_ko": ["벤치"],
                "category": "상체",
            }
        ],
    )
    llm = FakeLLM()
    llm.answers["ParsedLog"] = {
        "items": [
            {
                "exercise_id": 1,
                "measure": "reps",
                "uses_weight": True,
                "sets": 5,
                "reps": 5,
                "weight_kg": None,
                "minutes": None,
            }
        ],
        "has_unknown": False,
    }

    with Session() as http:
        http.trust_env = False
        calendar = GoogleCalendar(http, "exercise-test")
        discord = Discord(http, f"{origin}/webhooks/1/test", db=db)
        agent = WorkoutAgent(
            db=db,
            today=NOW.date,
            now=lambda: NOW,
            llm=lambda: llm,
            calendar=lambda: calendar,
            discord=lambda _: discord,
            weather=IndoorForecast,
        )
        runner = Runner([agent], db=db, send=lambda _, text: discord.notify(text))
        app = create_app(
            runner, fixed_token("local-test-token-for-workout-e2e-only", "owner-test")
        )
        app.include_router(router)
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token-for-workout-e2e-only"},
        )
        page = client.get("/workout")
        assert page.status_code == 200 and "핏 글로비" in page.text
        assert "local-test-token-for-workout-e2e-only" not in page.text
        base = f"/workspaces/{workspace}/agents/workout"
        assert (
            client.put(base, json={"config": {"lat": 37.5, "lon": 127}}).status_code
            == 200
        )
        installation = session.scalar(select(AgentInstallation))
        installation.installed_at = NOW - timedelta(days=7)
        session.flush()
        record = {
            "category": "상체",
            "text": "벤치 5x5",
            "done_on": "2026-12-20",
            "input_key": "web-e2e",
        }
        first = client.post(base + "/trigger", json=record)
        assert first.status_code == 202
        assert client.get(
            base + "/view", params={"log_id": first.json()["accepted_id"]}
        ).json() == {"parse_status": "ok"}
        assert client.post(base + "/trigger", json=record).json() == first.json()
        [question] = client.get(base + "/questions").json()
        assert list(question["fields"]) == ["0.weight_kg"]
        assert (
            client.post(
                base + "/trigger",
                json={
                    "question": question["id"],
                    "answer": "written",
                    "fields": {"0.weight_kg": "60"},
                },
            ).status_code
            == 202
        )
        assert client.get(base + "/questions").json() == []
        assert session.scalar(select(WorkoutLog.parse_status)) == "ok"
        item = session.scalar(select(WorkoutSessionItem))
        assert (item.sets, item.reps, item.weight_kg) == (5, 5, 60)
        assert client.get(f"/workspaces/{workspace}/snacks").json() == {"snacks": 1}
        assert len(llm.asked) == 1

        runner.run_scheduled("workout")
        [run] = client.get(
            f"/workspaces/{workspace}/runs?agent=workout&status=WAITING_APPROVAL"
        ).json()
        decision = f"/approvals/{run['run_id']}/decision"
        assert not events and not posts
        runner.send_notifications(now=NOW)
        assert not notifications
        runner.send_notifications(now=NOW.replace(hour=8, minute=0))
        assert (
            len(notifications) == 1
            and words.NOTICE[S.WAITING_APPROVAL] in notifications[0]
        )
        assert (
            session.scalar(
                select(Outbox.status).where(Outbox.kind == "approval_request")
            )
            == "sent"
        )
        assert not events and not posts

        payload = {"approved": True, "choice": "오늘은 가볍게"}
        assert client.post(decision, json=payload).json()["status"] == "SUCCEEDED"
        assert client.post(decision, json=payload).status_code == 409
        assert len(events) == len(posts) == 1
        assert next(iter(events.values()))["summary"] == "[운동] 상체 30분"
        assert "벤치 · 5세트 · 5회 · 60kg" in next(iter(posts.values()))["content"]
        runner.send_notifications(now=NOW.replace(hour=8, minute=0))
        assert len(notifications) == 1


class IndoorForecast:
    def forecast(self, *_):
        return SlotForecast(10, 0, 0)
