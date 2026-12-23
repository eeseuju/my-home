"""서버 로그 설정. 키, 토큰, 연결 주소, 사용자가 쓴 글은 남기지 않는다."""

import logging
from contextvars import ContextVar

# 지금 처리 중인 실행. 예: "dog:1a2b". 실행 밖에서는 "-"
current_run: ContextVar[str] = ContextVar("current_run", default="-")


def _add_run(record: logging.LogRecord) -> bool:
    record.run = current_run.get()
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
