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
