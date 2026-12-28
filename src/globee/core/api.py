"""웹이 부르는 API. 누구인지는 auth.py가, 그 사람의 글로브인지는 여기서 확인한다."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
    OAuth2AuthorizationCodeBearer,
)
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy.exc import DataError

from globee.core import store
from globee.core.affinity import MAX_SCORE
from globee.core.auth import CheckToken, LoginUnavailable
from globee.core.chat import MAX_CHAT, SEVERAL, Choice, choose
from globee.core.errors import InvalidInput
from globee.core.models import AgentInstallation, Memo, Run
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
Scope = Literal["team", "mine"]  # 팀 메모, 나의 메모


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


class AgentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool | None = None
    config: dict = Field(default_factory=dict)  # 바꿀 칸만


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
    llm: Callable[[], Any] | None = None,
) -> FastAPI:
    """login_url은 Keycloak realm 주소. /docs의 로그인 화면에만 쓴다.

    llm은 말로 시키기에 쓸 LLM을 여는 함수. 없으면 그 주소는 503이다.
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
            return store.list_globes(session, me)

    @app.post("/workspaces", status_code=201)
    def create_globe(body: NewGlobe, me: User) -> dict:
        with runner.db() as session:
            return {"id": store.create_globe(session, me, body.name), "name": body.name}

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
            choice = choose(runner.agents, rows, body.text, llm)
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

    @app.get("/workspaces/{ws}/runs")
    def runs(
        ws: UUID, me: User, status: RunStatus | None = None, agent: str | None = None
    ) -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.list_runs(session, ws, status, agent)

    @app.get("/workspaces/{ws}/counts")
    def counts(ws: UUID, me: User) -> dict[str, int]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.count_records(session, ws)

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
        return {"run_id": run_id, "status": status}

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
