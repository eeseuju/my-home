"""웹이 부르는 API. 로그인을 붙이기 전까지 시험용 토큰 하나로 사용자 한 명을 확인한다."""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.exc import DataError

from globee.core import store
from globee.core.errors import InvalidInput
from globee.core.runner import AlreadyDecided, ResumeUnavailable, Runner
from globee.core.scheduler import create_scheduler
from globee.core.states import RunStatus

log = logging.getLogger(__name__)

Token = Annotated[
    HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message


class Decision(BaseModel):
    approved: StrictBool  # "yes"나 1은 승인으로 보지 않는다
    choice: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


def create_app(runner: Runner, token: str, user: str) -> FastAPI:
    """token을 가진 사람을 user로 본다."""
    if len(token) < 32:
        raise ValueError("시험용 토큰은 32자 이상이어야 합니다")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """서버가 켜져 있는 동안만 정기 실행을 돌린다."""
        scheduler = create_scheduler(runner)
        scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown()  # 돌고 있는 작업은 끝내고 끈다

    app = FastAPI(title="Globee", lifespan=lifespan)
    _add_error_handlers(app)

    def current_user(sent: Token) -> str:
        if sent is None or not secrets.compare_digest(
            sent.credentials.encode(), token.encode()
        ):
            raise ApiError(401, "UNAUTHORIZED", "토큰이 없거나 틀렸어요")
        return user

    User = Annotated[str, Depends(current_user)]

    def check_globe(session, ws: UUID, owner: str) -> None:
        globe = store.get_globe(session, ws)
        if globe is None:
            raise ApiError(404, "NOT_FOUND", "없는 글로브예요")
        if globe.owner_user_id != owner:
            raise ApiError(403, "FORBIDDEN", "내 글로브가 아니에요")

    def check_run(run_id: UUID, owner: str) -> None:
        with runner.db() as session:
            run = store.get_run(session, run_id)
            if run is None:
                raise ApiError(404, "NOT_FOUND", "없는 실행이에요")
            installation = store.get_installation(session, run.installation_id)
            if installation is None:
                raise ApiError(404, "NOT_FOUND", "설치되지 않은 에이전트예요")
            check_globe(session, installation.workspace_id, owner)

    @app.get("/workspaces")
    def globes(me: User) -> list[dict]:
        with runner.db() as session:
            return store.list_globes(session, me)

    @app.post("/workspaces/{ws}/agents/{name}/trigger", status_code=202)
    def trigger(ws: UUID, name: str, payload: dict, me: User) -> dict:
        with runner.db() as session:
            check_globe(session, ws, me)
            installation = store.find_installation(session, ws, name)
        if installation is None:
            raise ApiError(404, "NOT_FOUND", "설치되지 않은 에이전트예요")
        accepted_id = runner.submit(installation.id, payload)
        return {"accepted_id": accepted_id}

    @app.get("/workspaces/{ws}/runs")
    def runs(ws: UUID, me: User, status: RunStatus | None = None) -> list[dict]:
        with runner.db() as session:
            check_globe(session, ws, me)
            return store.list_runs(session, ws, status)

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

    @app.exception_handler(Exception)
    def internal(request: Request, error: Exception):
        return reply(request, 500, "INTERNAL", "서버에 문제가 생겼어요")
