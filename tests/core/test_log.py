import logging

from globee.core.log import current_run, setup_logging


def test_log_shows_current_run(capsys):
    setup_logging()
    token = current_run.set("dog:1a2b")
    try:
        logging.getLogger("globee.test").info("시작")
    finally:
        current_run.reset(token)

    assert "INFO [dog:1a2b] globee.test: 시작" in capsys.readouterr().err


def test_log_hides_other_libraries(capsys):
    setup_logging()
    logging.getLogger("httpx").info("GET https://example.com?serviceKey=secret")

    assert "secret" not in capsys.readouterr().err


def test_log_hides_server_error_message(capsys):
    setup_logging()
    server = logging.getLogger("uvicorn.error")
    server.addHandler(logging.StreamHandler())
    try:
        raise RuntimeError("비밀 원문")
    except RuntimeError as error:
        server.error("Exception in ASGI application", exc_info=error)
    finally:
        server.handlers.clear()

    logged = capsys.readouterr().err
    assert "RuntimeError (test_log.py:" in logged
    assert "비밀 원문" not in logged
