"""서버 로그 설정. 키, 토큰, 연결 주소, 사용자가 쓴 글은 남기지 않는다."""

import logging
import traceback
from contextvars import ContextVar
from pathlib import Path

# 지금 처리 중인 실행. 예: "dog:1a2b". 실행 밖에서는 "-"
current_run: ContextVar[str] = ContextVar("current_run", default="-")


def _add_run(record: logging.LogRecord) -> bool:
    record.run = current_run.get()
    return True


def _hide_error_message(record: logging.LogRecord) -> bool:
    """오류 메시지에는 사용자가 쓴 글이 섞일 수 있어 종류와 위치만 남긴다."""
    if record.exc_info:
        _, error, trace = record.exc_info
        last = traceback.extract_tb(trace)[-1]
        record.msg = (
            f"{type(error).__name__} ({Path(last.filename).name}:{last.lineno})"
        )
        record.args, record.exc_info = (), None
    return True


def _hide_query(record: logging.LogRecord) -> bool:
    """접속 로그의 주소에서 ? 뒤를 지운다. 사용자가 찾는 값이 들어 있을 수 있다."""
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, path, version, status = record.args
        record.args = (client, method, str(path).split("?")[0], version, status)
    return True


def setup_logging() -> None:
    """프로그램이 시작할 때 한 번만 부른다."""
    handler = logging.StreamHandler()
    handler.addFilter(_add_run)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(run)s] %(name)s: %(message)s")
    )
    # 외부 라이브러리는 주소에 키를 담아 로그로 남길 수 있어 우리 로그만 켠다.
    logger = logging.getLogger("globee")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logging.getLogger("uvicorn.error").addFilter(_hide_error_message)
    logging.getLogger("uvicorn.access").addFilter(_hide_query)
