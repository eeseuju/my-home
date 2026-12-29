"""시험 글과 키는 모두 지어낸 것이다. 진짜 LLM은 부르지 않는다."""

import json
import logging
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select, update

from globee.adapters.llm import LLMRefusedError
from globee.agents.forge.models import ForgeReport, ForgeSubmission
from globee.agents.forge.rules import HELP_MESSAGE
from globee.agents.forge.schema import Extraction
from globee.agents.forge.store import accept, extract, purge
from globee.core.contract import PlatformContext
from globee.core.errors import InvalidInput, RejectedError, RetryableError
from globee.core.models import Run
from globee.core.states import RunStatus

TEXT = "어제 발표 자료를 못 만들었어. 날씨가 흐려서 그랬어."
MARK = "발표 자료"  # 원문 조각. 로그와 오류에 나오면 안 된다


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv("FORGE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("FORGE_HMAC_KEY", "t" * 32)


@pytest.fixture
def db(session):
    @contextmanager
    def nested():  # 실패하면 그 안에서 한 것만 취소된다
        with session.begin_nested():
            yield session

    return nested


@pytest.fixture
def ctx(install):
    return PlatformContext(
        workspace_id="", installation_id=str(install(agent="forge")), config=None
    )


def answer(**changes) -> dict:
    return {
        "risk": "none",
        "checked": [],
        "labels": [{"no": 1, "kind": "fact"}, {"no": 2, "kind": "excuse"}],
        "keep": [],
        "problem": ["발표 준비가 밀림"],
        "try_next": [],
        "candidates": [{"steps": ["목차 세 줄 적기"]}],
        "quip": "날씨는 죄가 없어요",
        "other_globe": 0,
        **changes,
    }


class FakeLLM:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result or answer(), error, []

    def __call__(self):
        return self

    def extract(self, instructions, user_text, schema, *, check=None):
        self.calls.append((instructions, user_text))
        if self.error:
            raise self.error
        parsed = schema.model_validate(self.result)
        if check and check(parsed):
            raise RejectedError("LLM 응답이 추가 검사를 통과하지 못했습니다")
        return parsed


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def submission(session, submission_id) -> ForgeSubmission:
    return session.get(ForgeSubmission, UUID(submission_id), populate_existing=True)


def run(session, ctx, submission_id, status, attempt):
    """core가 만든 실행을 흉내 낸다."""
    row = submission(session, submission_id)
    session.add(
        Run(
            installation_id=UUID(ctx.installation_id),
            business_key=row.input_key,
            attempt=attempt,
            status=status,
        )
    )
    session.flush()


def age(session, hours=0, days=0):
    past = func.now() - timedelta(hours=hours, days=days)
    session.execute(update(ForgeSubmission).values(created_at=past))
    session.execute(
        update(ForgeReport).values(delete_after=func.now() - timedelta(days=1))
    )


def test_raw_text_is_encrypted_then_replaced_by_the_report(session, db, ctx):
    submission_id = accept(ctx, {"text": TEXT}, db)
    assert MARK.encode() not in submission(session, submission_id).raw_text_enc

    llm = FakeLLM()
    report_id = extract(ctx.installation_id, submission_id, llm, db)

    report = session.get(ForgeReport, UUID(report_id))
    assert submission(session, submission_id).raw_text_enc is None
    assert MARK.encode() not in report.body_enc
    assert (report.excuse_chars > 0, report.safety_stop) == (True, False)
    instructions, user_text = llm.calls[0]
    assert MARK not in instructions
    assert json.loads(user_text)["sentences"][0]["no"] == 1
    # 다시 불러도 LLM을 또 부르지 않는다
    assert extract(ctx.installation_id, submission_id, llm, db) == report_id
    assert len(llm.calls) == 1


@pytest.mark.parametrize("text", ["죽고 싶어", "요즘 너무 힘들어서 그냥 죽고 싶어"])
def test_risky_text_is_not_stored(session, db, ctx, text):
    with pytest.raises(InvalidInput) as error:
        accept(ctx, {"text": text}, db)
    assert str(error.value) == HELP_MESSAGE
    assert count(session, ForgeSubmission) == 0


@pytest.mark.parametrize("text", [None, 3, "짧아", "가" * 3001])
def test_wrong_length_is_rejected(session, db, ctx, text):
    with pytest.raises(InvalidInput):
        accept(ctx, {"text": text}, db)
    assert count(session, ForgeSubmission) == 0


@pytest.mark.parametrize(
    "llm",
    [
        FakeLLM(answer(risk="possible", labels=[])),
        FakeLLM(error=LLMRefusedError("LLM이 답을 거절했습니다")),
    ],
)
def test_risk_or_refusal_keeps_nothing_but_the_flag(session, db, ctx, llm):
    submission_id = accept(ctx, {"text": TEXT}, db)
    report = session.get(
        ForgeReport, UUID(extract(ctx.installation_id, submission_id, llm, db))
    )
    assert (report.safety_stop, report.body_enc, report.excuse_chars) == (True, None, 0)
    assert submission(session, submission_id).raw_text_enc is None


@pytest.mark.parametrize(
    "llm",
    [
        FakeLLM(error=RetryableError("LLM 서버 오류입니다 (500)")),
        FakeLLM(answer(labels=[])),
    ],
)
def test_no_answer_means_no_report_and_raw_stays(session, db, ctx, llm):
    submission_id = accept(ctx, {"text": TEXT}, db)
    with pytest.raises((RetryableError, RejectedError)):
        extract(ctx.installation_id, submission_id, llm, db)
    assert count(session, ForgeReport) == 0
    assert submission(session, submission_id).raw_text_enc is not None


def test_report_and_raw_delete_happen_together(session, db, ctx, monkeypatch):
    submission_id = accept(ctx, {"text": TEXT}, db)

    def fail():
        raise RuntimeError("저장 실패")

    monkeypatch.setattr(session, "flush", fail)
    with pytest.raises(RuntimeError):
        extract(ctx.installation_id, submission_id, FakeLLM(), db)
    monkeypatch.undo()
    assert count(session, ForgeReport) == 0
    assert submission(session, submission_id).raw_text_enc is not None


def test_same_text_is_accepted_once(session, db, ctx):
    first = accept(ctx, {"text": TEXT}, db)
    assert accept(ctx, {"text": f"  {TEXT}  "}, db) == first
    assert count(session, ForgeSubmission) == 1


@pytest.mark.parametrize("failed_attempt", [1, 2])  # 2는 "다시 실행"이 실패한 경우
def test_failed_run_can_be_submitted_again(session, db, ctx, failed_attempt):
    submission_id = accept(ctx, {"text": TEXT}, db)
    age(session, hours=25)
    purge(ctx.installation_id, db)
    for attempt in range(1, failed_attempt + 1):
        run(session, ctx, submission_id, RunStatus.FAILED, attempt)

    assert accept(ctx, {"text": TEXT}, db) == submission_id
    row = submission(session, submission_id)
    assert row.attempt == failed_attempt + 1
    assert row.raw_text_enc is not None


@pytest.mark.parametrize("runs", [1, 2])
def test_same_text_after_the_report_expired_gets_a_new_attempt(session, db, ctx, runs):
    submission_id = accept(ctx, {"text": TEXT}, db)
    for attempt in range(1, runs + 1):
        run(session, ctx, submission_id, RunStatus.SKIPPED, attempt)
    extract(ctx.installation_id, submission_id, FakeLLM(), db)
    age(session, days=8)
    purge(ctx.installation_id, db)
    assert count(session, ForgeSubmission) == 0

    again = accept(ctx, {"text": TEXT}, db)
    # 같은 번호의 실행이 남아 있으면 core가 새 실행을 만들지 않는다
    assert submission(session, again).attempt == runs + 1


@pytest.mark.parametrize("key", [None, Fernet.generate_key().decode()])
def test_old_report_expires_after_the_key_changes_or_is_gone(
    session, db, ctx, monkeypatch, key
):
    submission_id = accept(ctx, {"text": TEXT}, db)
    extract(ctx.installation_id, submission_id, FakeLLM(), db)
    age(session, days=8)
    if key is None:
        monkeypatch.delenv("FORGE_ENCRYPTION_KEY")
    else:
        monkeypatch.setenv("FORGE_ENCRYPTION_KEY", key)

    purge(ctx.installation_id, db)

    assert count(session, ForgeReport) == count(session, ForgeSubmission) == 0


def test_diary_is_not_purged(session, db, ctx):
    submission_id = accept(ctx, {"text": TEXT}, db)
    extract(ctx.installation_id, submission_id, FakeLLM(), db)
    age(session, days=8)
    session.execute(update(ForgeReport).values(kept=True))
    purge(ctx.installation_id, db)
    assert count(session, ForgeReport) == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FORGE_ENCRYPTION_KEY", None),
        ("FORGE_HMAC_KEY", None),
        ("FORGE_ENCRYPTION_KEY", "not-a-key"),
        ("FORGE_ENCRYPTION_KEY", Fernet.generate_key().decode()),  # 모양은 맞는 다른 키
        ("FORGE_HMAC_KEY", "x" * 32),
    ],
)
def test_missing_or_wrong_key_reads_nothing_but_still_expires(
    session, db, ctx, monkeypatch, name, value
):
    submission_id = accept(ctx, {"text": TEXT}, db)
    before = submission(session, submission_id).raw_text_enc
    age(session, hours=25)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    with pytest.raises(RejectedError):
        extract(ctx.installation_id, submission_id, FakeLLM(), db)
    assert submission(session, submission_id).raw_text_enc == before
    assert count(session, ForgeReport) == 0

    purge(ctx.installation_id, db)
    session.expire_all()
    assert submission(session, submission_id).raw_text_enc is None


def test_received_text_is_marked(session, db, ctx):
    first = accept(ctx, {"text": TEXT, "received": True}, db)
    assert accept(ctx, {"text": TEXT, "received": True}, db) == first
    assert submission(session, first).received
    other = accept(ctx, {"text": TEXT + " 그리고 잤어.", "received": "yes"}, db)
    assert not submission(session, other).received


def test_text_and_keys_never_reach_logs_or_errors(
    session, db, ctx, caplog, monkeypatch
):
    caplog.set_level(logging.DEBUG)
    errors = []
    submission_id = accept(ctx, {"text": TEXT}, db)
    for llm in (FakeLLM(answer(labels=[])), FakeLLM(answer(labels=[{"no": 9}]))):
        try:
            extract(ctx.installation_id, submission_id, llm, db)
        except Exception as error:  # 잘못된 모양은 pydantic 오류가 난다
            if not llm.result["labels"]:
                errors.append(error)
    monkeypatch.setenv("FORGE_ENCRYPTION_KEY", "secret-but-not-a-key")
    with pytest.raises(RejectedError) as wrong:
        accept(ctx, {"text": TEXT}, db)
    errors.append(wrong.value)

    seen = caplog.text + "".join(f"{e!r}{e.__cause__!r}" for e in errors)
    for secret in (MARK, "발표 준비가 밀림", "secret-but-not-a-key", "t" * 32):
        assert secret not in seen
    assert wrong.value.__suppress_context__


def test_answer_schema_has_no_defaults():
    """답이 빠지면 안전으로 보지 않고 검사에 실패한다."""
    assert set(Extraction.model_json_schema()["required"]) == set(
        Extraction.model_fields
    )
