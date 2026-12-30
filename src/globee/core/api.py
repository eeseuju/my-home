"""웹이 부르는 API. 누구인지는 auth.py가, 그 사람의 글로브인지는 여기서 확인한다."""

import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
    OAuth2AuthorizationCodeBearer,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)
from sqlalchemy.exc import DataError

from globee.core import connections, settings, store, words
from globee.core.affinity import MAX_SCORE
from globee.core.auth import CheckToken, LoginUnavailable
from globee.core.chat import MAX_CHAT, SEVERAL, Choice, choose
from globee.core.connections import ConnectionMissing, in_globe
from globee.core.contract import AgentConfig
from globee.core.errors import Busy, InvalidInput, LookupUnavailable
from globee.core.models import AgentInstallation, Memo, Run, Workspace
from globee.core.quota import QuotaExceeded
from globee.core.runner import (
    AlreadyDecided,
    NotRetryable,
    NoView,
    ResumeUnavailable,
    RetryUnavailable,
    Runner,
    ViewUnavailable,
    check_config,
)
from globee.core.scheduler import create_scheduler
from globee.core.states import RunStatus

log = logging.getLogger(__name__)
MAX_MEMOS = 60  # 화면이 한 판에 보여 주는 수
MAX_GUEST_ENTRIES = 100  # 글로브 하나의 방명록
MAX_PER_GUEST = 5  # 한 사람이 한 글로브에 남기는 수
Scope = Literal["team", "mine"]  # 팀 메모, 나의 메모


def _is_admin(user: str) -> bool:
    """ADMIN_IDS에 적힌 로그인 사용자 ID. 비어 있으면 관리자가 없다."""
    listed = os.environ.get("ADMIN_IDS", "").split(",")
    return user in {one.strip() for one in listed if one.strip()}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message


class Decision(BaseModel):
    approved: StrictBool  # "yes"나 1은 승인으로 보지 않는다
    choice: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


class NewGlobe(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 주인은 본문으로 받지 않는다

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
    ]


class Install(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict = Field(default_factory=dict)


class Connect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: SecretStr  # 웹훅 주소, 토큰, 캘린더 ID. 응답과 로그에 남기지 않는다
    project_id: str | None = None  # todoist만. 비우면 관리함(Inbox)


class TodoCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    done: StrictBool


class AgentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool | None = None
    config: dict = Field(default_factory=dict)  # 바꿀 칸만


class AffinityDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 다섯 칸을 함께 보낸다

    affinity_points: StrictInt
    affinity_first_day: StrictInt
    affinity_first_loss: StrictInt
    affinity_second_day: StrictInt
    affinity_second_loss: StrictInt

    @model_validator(mode="after")
    def _same_limits_as_agents(self) -> "AffinityDefaults":
        AgentConfig(**dict(self))
        return self


class SettingsChange(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 보낸 것만 바꾼다

    auto_create_globe: StrictBool | None = None
    daily_llm_limit: (
        Annotated[StrictInt, Field(ge=0, le=settings.MAX_DAILY_LLM_LIMIT)] | None
    ) = None
    starter_agents: Annotated[list[str], Field(min_length=1)] | None = None
    affinity: AffinityDefaults | None = None
    words: dict[str, str | None] | None = None  # null이면 기본 글로
    # OpenAI 모델 이름 모양만 본다. 빈 글이면 .env의 값으로 돌아간다
    llm_model: (
        Annotated[str, StringConstraints(pattern=r"^([a-z][A-Za-z0-9._:-]{1,63})?$")]
        | None
    ) = None


class NewMemo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    color: Literal["yel", "pink", "mint", "sky"] = "yel"
    scope: Scope = "team"


class ChatText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CHAT),
    ]


class Visiting(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visitable: StrictBool


class NewGuestEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")  # 남긴 사람은 본문으로 받지 않는다

    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


def _show_memo(memo: Memo) -> dict:
    """화면이 쓰는 모양. at은 밀리초다."""
    at = int(memo.created_at.timestamp() * 1000)
    return {"id": memo.id, "text": memo.text, "color": memo.color, "at": at}


def _sent_token(login_url: str | None) -> Callable[..., object]:
    """요청의 Bearer 토큰을 꺼낸다. 로그인 서버가 있으면 /docs에서 로그인할 수 있다."""
    if login_url:
        oidc = f"{login_url.rstrip('/')}/protocol/openid-connect"
        return OAuth2AuthorizationCodeBearer(
            authorizationUrl=f"{oidc}/auth",
            tokenUrl=f"{oidc}/token",
            auto_error=False,
        )
    bearer = HTTPBearer(auto_error=False)

    def token(
        sent: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> str | None:
        return sent.credentials if sent else None

    return token


def create_app(
    runner: Runner,
    check_token: CheckToken,
    login_url: str | None = None,
    starter: tuple[str, ...] = (),
    auto_create: bool = False,
    first: tuple[str, ...] = (),
    llm: Callable[[], Any] | None = None,
    check_todoist: Callable[[str, str | None], None] | None = None,
    check_calendar: Callable[[str, str], None] | None = None,
    calendar_account: Callable[[], str] | None = None,
) -> FastAPI:
    """login_url은 Keycloak realm 주소. /docs의 로그인 화면에만 쓴다.

    starter는 새 글로브에 깔 수 있는 요정. auto_create는 글로브가 없는 계정에 만들어 줄지의
    기본값이고, 관리자가 화면에서 바꾸면 그 값을 쓴다. first는 관리자가 고르기 전에 새 글로브에
    까는 요정. 비우면 starter 전부다. llm은 말로 시키기에 쓸 LLM을 여는 함수. 없으면 그 주소는 503이다.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """서버가 켜져 있는 동안만 정기 실행을 돌린다."""
        scheduler = create_scheduler(runner)
        scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown()  # 돌고 있는 작업은 끝내고 끈다

    # 추적을 켜면 FastAPI가 요청 주소까지 보내서 끈다
    app = FastAPI(
        title="Globee",
        lifespan=lifespan,
        telemetry={"tracing": False},
        swagger_ui_init_oauth={
            "clientId": "globee-web",
            "usePkceWithAuthorizationCodeGrant": True,
        }
        if login_url
        else None,
    )
    _add_error_handlers(app)

    Token = Annotated[str | None, Depends(_sent_token(login_url))]

    def current_user(sent: Token) -> str:
        user = check_token(sent) if sent else None
        if not user:
            raise ApiError(401, "UNAUTHORIZED", "토큰이 없거나 틀렸어요")
        return user

    User = Annotated[str, Depends(current_user)]

    def current_admin(me: User) -> str:
        if not _is_admin(me):
            raise ApiError(403, "FORBIDDEN", "관리자만 볼 수 있어요")
        return me

    Admin = Annotated[str, Depends(current_admin)]

    # 관리자 주소는 설정 말고는 읽기만 한다. 글, 카드, 설정값, 키, 연결 값은 내보내지 않는다
    @app.get("/admin/me")
    def admin_me(me: User) -> dict[str, bool]:
        return {"admin": _is_admin(me)}

    @app.get("/admin/workspaces")
    def admin_globes(me: Admin) -> list[dict]:
        with runner.db() as session:
            return store.list_all_globes(session)

    @app.get("/admin/runs/counts")
    def admin_counts(me: Admin) -> dict[str, int]:
        with runner.db() as session:
            found = store.count_runs_by_status(session)
        return {status: found.get(status, 0) for status in RunStatus}

    @app.get("/admin/runs/failed")
    def admin_failed(me: Admin) -> list[dict]:
        with runner.db() as session:
            return store.list_failed_runs(session)

    def check_globe(session, ws: UUID, owner: str) -> None:
        globe = store.get_globe(session, ws)
        if globe is None:
            raise ApiError(404, "NOT_FOUND", "없는 글로브예요")
        if globe.owner_user_id != owner:
            raise ApiError(403, "FORBIDDEN", "내 글로브가 아니에요")

    def check_run(run_id: UUID, owner: str) -> tuple[Run, str]:
        """(실행, 에이전트 이름). 내 글로브의 실행이 아니면 막는다."""
        with runner.db() as session:
            run = store.get_run(session, run_id)
            if run is None:
                raise ApiError(404, "NOT_FOUND", "없는 실행이에요")
            installation = store.get_installation(session, run.installation_id)
            if installation is None:
                raise ApiError(404, "NOT_FOUND", "설치되지 않은 에이전트예요")
            check_globe(session, installation.workspace_id, owner)
            return run, installation.agent

    @app.get("/workspaces")
    def globes(me: User) -> list[dict]:
        with runner.db() as session:
            found = store.list_globes(session, me)
            if (
                not found
                and starter
                and settings.value(session, settings.AUTO_CREATE_GLOBE, auto_create)
            ):
                store.create_first_globe(session, me, chosen_starter(session))
                found = store.list_globes(session, me)
            return found

    # 계정당 하나가 정책이지만 다중 생성 코드는 열어둔다
    @app.post("/workspaces", status_code=201)
    def create_globe(body: NewGlobe, me: User) -> dict:
        with runner.db() as session:
            return {"id": store.create_globe(session, me, body.name), "name": body.name}

    first_agents = [name for name in first if name in starter] or list(starter)

    def chosen_starter(session) -> tuple[str, ...]:
        chosen = settings.value(session, settings.STARTER_AGENTS, first_agents)
        # 고른 뒤에 키가 없어져 못 까는 요정은 뺀다
        return tuple(name for name in chosen if name in starter) or starter

    def show_settings(session) -> dict:
        defaults = {
            settings.AUTO_CREATE_GLOBE: auto_create,
            settings.DAILY_LLM_LIMIT: settings.DEFAULT_DAILY_LLM_LIMIT,
            settings.STARTER_AGENTS: first_agents,
            settings.AFFINITY: AgentConfig().model_dump(
                include=set(AffinityDefaults.model_fields)
            ),
            settings.WORDS: {},
            settings.LLM_MODEL: os.environ.get("LLM_MODEL", ""),
        }
        shown = {}
        for name, default in defaults.items():
            last = settings.latest(session, name)
            shown[name] = {
                "value": default if last is None else last.value,
                "default": default,
                "changed_by": last and last.changed_by,
                "changed_at": last and last.changed_at,
            }
        shown[settings.STARTER_AGENTS]["value"] = list(chosen_starter(session))
        shown[settings.STARTER_AGENTS]["choices"] = list(starter)
        shown[settings.WORDS]["default"] = words.DEFAULTS
        shown[settings.LLM_MODEL]["value"] = (
            shown[settings.LLM_MODEL]["value"] or defaults[settings.LLM_MODEL]
        )
        return shown

    @app.get("/admin/settings")
    def admin_settings(me: Admin) -> dict:
        with runner.db() as session:
            return show_settings(session)

    @app.get("/admin/settings/history")
    def settings_history(me: Admin) -> list[dict]:
        with runner.db() as session:
            return settings.history(session)

    @app.patch("/admin/settings")
    def change_settings(body: SettingsChange, me: Admin) -> dict:
        new = body.model_dump(exclude_none=True)
        if not set(new.get(settings.STARTER_AGENTS, [])) <= set(starter):
            raise InvalidInput("깔 수 없는 요정이 있어요")
        if settings.STARTER_AGENTS in new:
            new[settings.STARTER_AGENTS] = list(
                dict.fromkeys(new[settings.STARTER_AGENTS])
            )
        with runner.db() as session:
            if settings.WORDS in new:
                merged = settings.value(session, settings.WORDS, {})
                for key, text in (body.words or {}).items():
                    if key not in words.DEFAULTS:
                        raise InvalidInput(f"없는 문구예요: {key}")
                    if text is None:
                        merged = {k: v for k, v in merged.items() if k != key}
                        continue
                    try:
                        merged = {**merged, key: words.check(key, text)}
                    except ValueError as error:
                        raise InvalidInput(str(error)) from None
                new[settings.WORDS] = merged
            for name, value in new.items():
                settings.change(session, name, value, me)
            return show_settings(session)

    def find_installation(ws: UUID, name: str, owner: str) -> AgentInstallation:
        with runner.db() as session:
            check_globe(session, ws, owner)
            installation = store.find_installation(session, ws, name)
        if installation is None:
            raise ApiError(404, "NOT_FOUND", "설치되지 않은 에이전트예요")
        return installation

    def show_agent(row: AgentInstallation) -> dict:
        agent = runner.agents.get(row.agent)
        config = row.config
        if agent:
            try:  # 직접 정하지 않은 칸은 기본값으로 채워 보여 준다
                config = check_config(agent, config).model_dump(mode="json")
                rule = runner.affinity_rule(row)  # 관리자 기본값까지 반영한 값
                shared = rule.model_dump(include=set(AffinityDefaults.model_fields))
                config |= {k: v for k, v in shared.items() if k in config}
            except InvalidInput:  # 꼭 필요한 설정을 아직 안 넣었다
                pass
        return {
            "name": row.agent,
            "title": agent.title if agent else row.agent,
            "enabled": row.enabled,
            "config": config,
            "affinity": runner.affinity(row),
        }

    @app.get("/workspaces/{ws}/overview")
    def home(ws: UUID, me: User) -> dict:
        """화면 하나에 보여 줄 것: 내가 할 일, 요정별 상태, 간식, 최근 기록."""
        with runner.db() as session:
            check_globe(session, ws, me)
            rows = store.list_installations(session, ws)
            snacks_left = store.count_snacks(session, ws)
        shown = [
            {k: v for k, v in show_agent(row).items() if k != "config"} for row in rows
        ]
        return {**runner.home(ws), "agents": shown, "snacks": snacks_left}

    @app.get("/workspaces/{ws}/agents/{name}/overview")
    def agent_overview(ws: UUID, name: str, me: User) -> dict:
        """Discord `/현황`과 같은 줄."""
        installation = find_installation(ws, name, me)
        try:
            return {"lines": runner.overview(installation.id)}
        except InvalidInput:  # 꺼진 요정
            raise
        except Exception as error:  # 외부 서비스. 문구에는 내용이 섞일 수 있다
            log.error("현황 읽기 실패: %s (%s)", name, type(error).__name__)
            raise ApiError(503, "VIEW_UNAVAILABLE", "지금은 볼 수 없어요") from None

    @app.get("/workspaces/{ws}/snacks")
    def snacks(ws: UUID, me: User) -> dict[str, int]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return {"snacks": store.count_snacks(session, ws)}

    @app.post("/workspaces/{ws}/agents/{name}/snack")
    def give_snack(ws: UUID, name: str, me: User) -> dict:
        """간식 하나를 이 요정에게 준다. 오르는 점수는 서버가 정한다."""
        installation = find_installation(ws, name, me)
        with runner.db() as session:
            # 잠근 뒤에 점수를 본다. 먼저 보면 동시에 눌러 가득 찬 곳에 또 쓴다
            store.lock_globe(session, ws)
            if runner.affinity(installation)["score"] >= MAX_SCORE:  # 헛되이 안 쓰게
                raise ApiError(409, "AFFINITY_FULL", "친밀도가 가득 찼어요")
            points = runner.affinity_rule(installation).affinity_points
            if not store.give_snack(session, ws, installation.id, points):
                raise ApiError(409, "NO_SNACK", "간식이 없어요. 할 일을 하면 생겨요")
            left = store.count_snacks(session, ws)
        return {"affinity": runner.affinity(installation), "snacks": left}

    @app.get("/workspaces/{ws}/agents")
    def agents(ws: UUID, me: User) -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return [show_agent(row) for row in store.list_installations(session, ws)]

    @app.put("/workspaces/{ws}/agents/{name}")
    def install_agent(
        ws: UUID, name: str, me: User, body: Install | None = None
    ) -> dict:
        with runner.db() as session:
            check_globe(session, ws, me)
        runner.install(ws, name, body.config if body else {})
        return show_agent(find_installation(ws, name, me))

    @app.patch("/workspaces/{ws}/agents/{name}")
    def change_agent(ws: UUID, name: str, body: AgentChange, me: User) -> dict:
        installation = find_installation(ws, name, me)
        runner.configure(installation.id, body.config, body.enabled)
        return show_agent(find_installation(ws, name, me))

    @app.delete("/workspaces/{ws}/agents/{name}/data", status_code=204)
    def erase_data(ws: UUID, name: str, me: User) -> None:
        """이 요정이 모은 자료를 지운다. 되돌릴 수 없다."""
        installation = find_installation(ws, name, me)
        try:
            runner.erase(installation.id)
        except Busy as error:
            raise ApiError(409, "BUSY", str(error)) from None

    @app.get("/workspaces/{ws}/agents/{name}/questions")
    def questions(ws: UUID, name: str, me: User) -> list[dict]:
        row = find_installation(ws, name, me)
        if not row.enabled or row.agent not in runner.agents:
            return []
        try:
            return [asdict(question) for question in runner.questions(row.id)]
        except Exception as error:
            # 오류 문구에는 질문 내용이 섞일 수 있어 종류만 남기고 밖으로 내지 않는다
            log.error("질문 읽기 실패: %s (%s)", row.agent, type(error).__name__)
            raise ApiError(500, "INTERNAL", "질문을 읽지 못했어요") from None

    @app.get("/workspaces/{ws}/agents/{name}/view")
    def view(ws: UUID, name: str, me: User, request: Request) -> dict:
        installation = find_installation(ws, name, me)
        return runner.view(installation.id, dict(request.query_params))

    def body_metrics(ws: UUID, me: str):
        installation = find_installation(ws, "workout", me)
        service = getattr(runner.agents.get("workout"), "body_metrics", None)
        if service is None:
            raise ApiError(404, "NOT_FOUND", "몸 기록을 지원하지 않아요")
        return installation.id, service

    @app.put("/workspaces/{ws}/agents/workout/body-metrics/{day}")
    def save_body_metric(
        ws: UUID, day: date, payload: dict, me: User, response: Response
    ) -> dict:
        installation, service = body_metrics(ws, me)
        response.headers["Cache-Control"] = "no-store"
        with runner.db() as session:
            return service.save(session, installation, day, payload)

    @app.get("/workspaces/{ws}/agents/workout/body-metrics")
    def list_body_metrics(ws: UUID, me: User, response: Response) -> list[dict]:
        installation, service = body_metrics(ws, me)
        response.headers["Cache-Control"] = "no-store"
        with runner.db() as session:
            return service.list(session, installation)

    @app.delete("/workspaces/{ws}/agents/workout/body-metrics/{day}", status_code=204)
    def delete_body_metric(ws: UUID, day: date, me: User) -> Response:
        installation, service = body_metrics(ws, me)
        with runner.db() as session:
            service.delete(session, installation, day)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.get("/workspaces/{ws}/agents/workout/body-report")
    def body_report(ws: UUID, me: User, response: Response) -> dict:
        installation, service = body_metrics(ws, me)
        response.headers["Cache-Control"] = "no-store"
        with runner.db() as session:
            return service.report(session, installation)

    @app.post("/workspaces/{ws}/agents/{name}/trigger", status_code=202)
    def trigger(ws: UUID, name: str, payload: dict, me: User) -> dict:
        installation = find_installation(ws, name, me).id
        existing = runner.existing(installation, payload)
        accepted_id = runner.submit(installation, payload)
        found = {"existing": existing} if existing else {}
        return {"accepted_id": accepted_id} | found

    @app.post("/workspaces/{ws}/chat")
    def chat(ws: UUID, body: ChatText, me: User) -> dict:
        with runner.db() as session:
            check_globe(session, ws, me)
            # 자는 요정도 후보다. 그래야 깨우라고 알려 줄 수 있다
            rows = {
                row.agent: row
                for row in store.list_installations(session, ws)
                if row.agent in runner.agents
            }
        unavailable = ApiError(
            503,
            "CHAT_UNAVAILABLE",
            "지금은 말을 알아듣지 못해요. 잠시 뒤 다시 해 주세요",
        )
        if llm is None:
            raise unavailable
        try:
            # 글로브 안에서 불러야 관리자가 고른 모델과 하루 AI 횟수가 적용된다
            with in_globe(runner.db, ws):
                choice = choose(runner.agents, rows, body.text, llm)
        except QuotaExceeded:  # 다 썼다는 말은 그대로 알려 준다
            raise
        except Exception as error:  # 오류 문구에는 적은 말이 섞일 수 있어 종류만 남긴다
            log.error("말 알아듣기 실패 (%s)", type(error).__name__)
            raise unavailable from None
        answer = {"status": "none", "agent": None, "job": None, "accepted_id": None}
        if choice == SEVERAL:
            return answer | {"status": "several"}
        if not isinstance(choice, Choice):
            return answer
        answer |= {"agent": choice.agent, "job": choice.job}
        row = rows[choice.agent]
        if not row.enabled:
            return answer | {"status": "sleeping"}
        existing = runner.existing(row.id, choice.payload)  # trigger와 같다
        accepted_id = runner.submit(row.id, choice.payload)
        found = {"existing": existing} if existing else {}
        return answer | {"status": "accepted", "accepted_id": accepted_id} | found

    @app.post("/workspaces/{ws}/agents/workout/recommend")
    def recommend_workout(ws: UUID, me: User) -> dict:
        installation = find_installation(ws, "workout", me)
        runner.expire_approvals()  # 지난 카드가 닫혀야 다시 물을 수 있다
        status, existing = runner.run_requested(installation.id)
        workout: Any = runner.agents["workout"]
        says = workout.requested_says(status, existing, web=True)
        return {"status": status, "existing": existing, "message": says}

    @app.get("/workspaces/{ws}/runs")
    def runs(
        ws: UUID,
        me: User,
        status: RunStatus | None = None,
        agent: str | None = None,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            found = store.list_runs(session, ws, status, agent, offset)
        return runner.with_card_text(ws, found)

    @app.get("/workspaces/{ws}/keeps")
    def keeps(ws: UUID, me: User) -> list[dict]:
        """추억 물건을 받은 때. 친밀도 기록에서 센다."""
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.list_milestones(session, ws)

    @app.get("/workspaces/{ws}/counts")
    def counts(ws: UUID, me: User) -> dict[str, int]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.count_records(session, ws)

    @app.get("/workspaces/{ws}/visiting")
    def visiting(ws: UUID, me: User) -> dict:
        """방문 허용과 방문 수. 누가 왔는지는 주지 않는다."""
        with runner.db() as session:
            check_globe(session, ws, me)
            return {
                "visitable": store.is_visitable(session, ws),
                **store.count_visits(session, ws),
            }

    @app.put("/workspaces/{ws}/visiting")
    def set_visiting(ws: UUID, body: Visiting, me: User) -> dict[str, bool]:
        with runner.db() as session:
            check_globe(session, ws, me)
            store.set_visitable(session, ws, body.visitable)
        return {"visitable": body.visitable}

    @app.get("/workspaces/{ws}/invite")
    def invite(ws: UUID, me: User) -> dict[str, str | None]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return {"code": store.get_invite(session, ws)}

    @app.post("/workspaces/{ws}/invite")
    def reset_invite(ws: UUID, me: User) -> dict[str, str]:
        """초대 코드를 만들거나 초기화한다."""
        with runner.db() as session:
            check_globe(session, ws, me)
            return {"code": store.reset_invite(session, ws)}

    def open_globe(session, code: str) -> Workspace:
        """초대 코드의 글로브. 없는 코드와 닫은 글로브는 구별되지 않게 답한다."""
        ws = store.invited_globe(session, code)
        globe = store.get_globe(session, ws) if ws else None
        if globe is None or not store.is_visitable(session, globe.id):
            raise ApiError(404, "NOT_FOUND", "방문할 수 없는 글로브예요")
        return globe

    # 방문자에게는 겉모습(이름, 켜 둔 요정)만 준다. 방명록도 읽지 못한다
    @app.get("/visit/{code}")
    def visit(code: str, me: User) -> dict:
        with runner.db() as session:
            globe = open_globe(session, code)
            if globe.owner_user_id != me:
                store.add_visit(session, globe.id, me)
            rows = store.list_installations(session, globe.id)
            return {
                "name": globe.name,
                "fairies": [row.agent for row in rows if row.enabled],
            }

    @app.post("/visit/{code}/guestbook", status_code=201)
    def sign_guestbook(code: str, body: NewGuestEntry, me: User) -> dict:
        with runner.db() as session:
            globe = open_globe(session, code)
            if globe.owner_user_id == me:
                raise ApiError(403, "FORBIDDEN", "내 글로브에는 남기지 않아요")
            entry = store.add_guest_entry(
                session, globe.id, me, body.text, MAX_GUEST_ENTRIES, MAX_PER_GUEST
            )
        if entry is None:
            raise ApiError(409, "GUESTBOOK_FULL", "방명록을 더 남길 수 없어요")
        return {"id": entry}

    @app.get("/workspaces/{ws}/connections")
    def list_connections(ws: UUID, me: User) -> dict:
        """연결한 서비스 이름만. 값은 어디에도 돌려주지 않는다.

        from_env는 주인이 .env로 쓰고 있는 것이다. 남에게는 늘 비어 있다.
        """
        with runner.db() as session:
            check_globe(session, ws, me)
            return {
                "connected": connections.linked(session, ws),
                "from_env": connections.from_env()
                if me in connections.owners()
                else [],
            }

    Service = Literal["discord", "todoist", "google_calendar"]
    unavailable = ApiError(503, "CONNECTION_UNAVAILABLE", "지금은 연결할 수 없어요")

    @app.get("/workspaces/{ws}/connections/google_calendar/code")
    def calendar_code(ws: UUID, me: User) -> dict:
        """캘린더를 공유할 계정과, 그 캘린더에 만들 일정의 제목."""
        with runner.db() as session:
            check_globe(session, ws, me)
        if calendar_account is None:
            raise unavailable
        try:
            return {
                "share_with": calendar_account(),
                "code": connections.proof_code(ws),
            }
        except (ConnectionMissing, KeyError, OSError, ValueError):  # 서버 설정이 없다
            raise unavailable from None

    def verify(ws: UUID, service: str, value: str, project: str | None) -> str:
        """밖에서 확인하고 저장할 글을 돌려준다. DB를 잡지 않은 채 부른다."""
        if not connections.SHAPES[service].fullmatch(value) or (
            project is not None
            and (
                service != "todoist"
                or not connections.TODOIST_PROJECT.fullmatch(project)
            )
        ):
            raise InvalidInput("값의 모양이 맞지 않아요. 그대로 복사해 넣어 주세요")
        if service == "discord":
            return value
        try:
            if service == "todoist" and check_todoist:
                check_todoist(value, project)
                return f"{value}\n{project}" if project else value
            if service == "google_calendar" and check_calendar:
                check_calendar(value, connections.proof_code(ws))
                return value
            raise unavailable
        except InvalidInput:
            raise
        except LookupUnavailable:
            raise ApiError(
                503,
                "CONNECTION_UNAVAILABLE",
                "확인하지 못했어요. 잠시 뒤 다시 해 주세요",
            ) from None
        except (ConnectionMissing, KeyError, OSError, ValueError):
            raise unavailable from None

    @app.put("/workspaces/{ws}/connections/{service}", status_code=204)
    def connect(ws: UUID, service: Service, body: Connect, me: User) -> None:
        with runner.db() as session:
            check_globe(session, ws, me)
        value = body.value.get_secret_value()
        stored = verify(ws, service, value, body.project_id)
        with runner.db() as session:
            try:
                connections.save(session, ws, service, stored)
            except ConnectionMissing:  # 암호화 키가 없다
                raise unavailable from None

    @app.delete("/workspaces/{ws}/connections/{service}", status_code=204)
    def disconnect(ws: UUID, service: Service, me: User) -> None:
        with runner.db() as session:
            check_globe(session, ws, me)
            connections.remove(session, ws, service)

    def forge_todos(ws: UUID, me: str):
        installation = find_installation(ws, "forge", me)
        agent = runner.agents.get("forge")
        if agent is None or not hasattr(agent, "todos"):
            raise ApiError(404, "NOT_FOUND", "할 일 목록이 없어요")
        # 꺼 둔 요정의 할 일도 보고 체크할 수 있다
        return cast(Any, runner._load(installation.id, enabled_only=False))

    @app.get("/workspaces/{ws}/agents/forge/todos")
    def list_todos(ws: UUID, me: User) -> list[dict]:
        """Todoist 대신 앱에 저장한 제련소 할 일."""
        agent, ctx = forge_todos(ws, me)
        return agent.todos(ctx)

    @app.patch("/workspaces/{ws}/agents/forge/todos/{todo_id}", status_code=204)
    def check_todo(ws: UUID, todo_id: UUID, body: TodoCheck, me: User) -> None:
        agent, ctx = forge_todos(ws, me)
        if not agent.check_todo(ctx, todo_id, body.done):
            raise ApiError(404, "NOT_FOUND", "없는 할 일이에요")

    @app.get("/workspaces/{ws}/guestbook")
    def guestbook(ws: UUID, me: User) -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.list_guest_entries(session, ws)

    @app.delete("/workspaces/{ws}/guestbook/{entry_id}", status_code=204)
    def delete_guest_entry(ws: UUID, entry_id: UUID, me: User) -> None:
        with runner.db() as session:
            check_globe(session, ws, me)
            if not store.delete_guest_entry(session, ws, entry_id):
                raise ApiError(404, "NOT_FOUND", "없는 방명록이에요")

    @app.get("/workspaces/{ws}/memos")
    def memos(ws: UUID, me: User, scope: Scope = "team") -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return [_show_memo(m) for m in store.list_memos(session, ws, scope)]

    @app.post("/workspaces/{ws}/memos", status_code=201)
    def add_memo(ws: UUID, body: NewMemo, me: User) -> dict:
        with runner.db() as session:
            check_globe(session, ws, me)
            memo = store.add_memo(
                session, ws, body.scope, body.text, body.color, MAX_MEMOS
            )
            if memo is None:
                message = "메모가 너무 많아요. 오래된 메모를 떼고 다시 붙여 주세요"
                raise ApiError(409, "MEMO_FULL", message)
            return _show_memo(memo)

    @app.delete("/workspaces/{ws}/memos/{memo_id}", status_code=204)
    def delete_memo(ws: UUID, memo_id: UUID, me: User) -> None:
        with runner.db() as session:
            check_globe(session, ws, me)
            if not store.delete_memo(session, ws, memo_id):
                raise ApiError(404, "NOT_FOUND", "없는 메모예요")

    @app.get("/workspaces/{ws}/records")
    def records(ws: UUID, me: User, agent: str | None = None) -> dict:
        if agent is None:
            with runner.db() as session:
                check_globe(session, ws, me)
        else:
            find_installation(ws, agent, me)  # 설치되지 않은 이름이면 404
        found, failed = runner.records(ws, agent)
        return {"records": found, "failed": failed}

    @app.get("/runs/{run_id}")
    def run_detail(run_id: UUID, me: User) -> dict:
        run, name = check_run(run_id, me)
        with runner.db() as session:
            history = store.list_audit(session, run_id)
        return {
            "run_id": run_id,
            "agent": name,
            "status": run.status,
            "external_ids": run.external_ids,
            "errors": run.errors,
            "created_at": run.created_at,
            "updated_at": run.updated_at,
            "audit": history,
        }

    @app.post("/runs/{run_id}/retry")
    def retry(run_id: UUID, me: User) -> dict:
        check_run(run_id, me)
        new_id = runner.retry(run_id)
        run, _ = check_run(new_id, me)
        return {"run_id": new_id, "status": run.status}

    @app.get("/approvals/{run_id}")
    def card(run_id: UUID, me: User) -> dict:
        check_run(run_id, me)
        return {"run_id": run_id, **runner.card(run_id)}

    @app.post("/approvals/{run_id}/decision")
    def decide(run_id: UUID, body: Decision, me: User) -> dict:
        check_run(run_id, me)
        status = runner.decide(run_id, body.approved, me, body.choice, body.reason)
        done = {"run_id": run_id, "status": status}
        if status == RunStatus.SUCCEEDED and runner.saved_in_app(run_id):
            done["message"] = "앱에 저장했어요"
        return done

    return app


def _add_error_handlers(app: FastAPI) -> None:
    """모든 오류를 {code, message, run_id} 모양으로 바꾼다. 사용자가 넣은 값은 넣지 않는다."""

    def reply(request: Request, status: int, code: str, message: str) -> JSONResponse:
        run_id = request.path_params.get("run_id")
        body = {"code": code, "message": message, "run_id": run_id and str(run_id)}
        return JSONResponse(body, status_code=status)

    @app.exception_handler(ApiError)
    def api_error(request: Request, error: ApiError):
        return reply(request, error.status, error.code, error.message)

    @app.exception_handler(LoginUnavailable)
    def login_unavailable(request: Request, error: LoginUnavailable):
        log.warning("로그인 서버에 연결할 수 없어 503으로 답합니다")
        message = "로그인 서버에 연결할 수 없어요. 잠시 뒤 다시 해 주세요"
        return reply(request, 503, "LOGIN_UNAVAILABLE", message)

    @app.exception_handler(InvalidInput)
    def invalid_input(request: Request, error: InvalidInput):
        return reply(request, 422, "INVALID_INPUT", str(error))

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, error: RequestValidationError):
        return reply(request, 422, "INVALID_INPUT", "보낸 값의 형식이 올바르지 않아요")

    @app.exception_handler(DataError)
    @app.exception_handler(UnicodeEncodeError)
    def cannot_save(request: Request, error: Exception):
        # 우리 코드 잘못일 수도 있어 종류를 남긴다. 메시지에는 원문이 섞일 수 있다
        log.warning("저장하지 못함: %s", type(error).__name__)
        return reply(request, 422, "INVALID_INPUT", "저장할 수 없는 글자가 들어 있어요")

    @app.exception_handler(AlreadyDecided)
    def already_decided(request: Request, error: AlreadyDecided):
        return reply(request, 409, "ALREADY_DECIDED", "승인을 기다리는 실행이 아니에요")

    @app.exception_handler(ResumeUnavailable)
    def resume_unavailable(request: Request, error: ResumeUnavailable):
        message = "서버가 다시 켜져서 이어 갈 수 없어요. 거절만 할 수 있어요"
        return reply(request, 409, "RESUME_UNAVAILABLE", message)

    @app.exception_handler(NotRetryable)
    def not_retryable(request: Request, error: NotRetryable):
        return reply(request, 409, "NOT_RETRYABLE", "다시 실행할 수 없는 상태예요")

    @app.exception_handler(RetryUnavailable)
    def retry_unavailable(request: Request, error: RetryUnavailable):
        message = "지금은 이 일을 다시 실행할 수 없어요"
        return reply(request, 409, "RETRY_UNAVAILABLE", message)

    @app.exception_handler(NoView)
    def no_view(request: Request, error: NoView):
        return reply(request, 404, "NOT_FOUND", "열어 볼 화면이 없는 에이전트예요")

    @app.exception_handler(ViewUnavailable)
    def view_unavailable(request: Request, error: ViewUnavailable):
        return reply(request, 503, "VIEW_UNAVAILABLE", "지금은 볼 수 없어요")

    @app.exception_handler(Exception)
    def internal(request: Request, error: Exception):
        return reply(request, 500, "INTERNAL", "서버에 문제가 생겼어요")
