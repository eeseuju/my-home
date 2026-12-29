"""끝난 지 30일 지난 작업 폴더만 지운다."""

from contextlib import nullcontext
from datetime import datetime, timedelta

from globee.agents.translator import short_id
from globee.agents.translator.models import TranslatorJob
from globee.agents.translator.worker import Worker
from globee.core.outbox import SEOUL


def test_only_old_closed_job_folders_are_removed(session, install, tmp_path):
    now = datetime.now(SEOUL)
    mine, other = install("mine", "translator"), install("other", "translator")
    folders = {}
    for name, owner, status, days, parts in (
        ("old", mine, "closed", 31, ("원본", "작업자료")),
        ("recent", mine, "closed", 29, ("원본", "작업자료")),
        ("open", mine, "done", 31, ("원본", "작업자료")),
        ("others", other, "closed", 31, ("원본", "작업자료")),
        ("handmade", mine, "closed", 31, ()),
    ):
        job = TranslatorJob(
            installation_id=owner,
            mail_id=name,
            status=status,
            updated_at=now - timedelta(days=days),
        )
        session.add(job)
        session.flush()
        folders[name] = tmp_path / f"2026-11-01 a {name} {short_id(job)}"
        folders[name].mkdir()
        for part in parts:
            (folders[name] / part).mkdir()
    worker = Worker(db=lambda: nullcontext(session), folder=lambda: tmp_path)

    worker._clean(mine)

    assert sorted(n for n, f in folders.items() if not f.exists()) == ["old"]
