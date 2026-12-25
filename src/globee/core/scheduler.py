"""정기 실행과 정리를 시간에 맞춰 부른다. 서버가 여럿이면 서버마다 하나씩 돈다.

같은 일은 업무 키로, 같은 승인은 결정 저장으로 한 번만 처리된다.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from globee.core.runner import Runner

log = logging.getLogger(__name__)
TIMEZONE = "Asia/Seoul"
CLEANUP_MINUTES = 5
NOTIFY_MINUTES = 1


def _quietly(job: Callable[..., object], *args: str) -> None:
    """APScheduler는 오류 문구까지 남겨서, 종류만 남기고 여기서 삼킨다."""
    try:
        job(*args)
    except Exception as error:
        log.error("정기 작업 실패: %s (%s)", job.__name__, type(error).__name__)


def create_scheduler(runner: Runner) -> BackgroundScheduler:
    """작업을 등록만 한다. start()는 부른 쪽이 한다."""
    scheduler = BackgroundScheduler(
        timezone=TIMEZONE,
        # 기본값 1초면 조금만 늦어도 그 회차를 건너뛴다
        job_defaults={
            "coalesce": True,
            "max_instances": 1,
            "misfire_grace_time": None,
        },
    )
    for agent in runner.agents.values():
        if agent.schedule:
            kwargs: dict[str, object] = {}
            if getattr(agent, "run_on_startup", False):
                kwargs["next_run_time"] = datetime.now(ZoneInfo(TIMEZONE))
            scheduler.add_job(
                _quietly,
                # 시간대를 안 주면 스케줄러가 아니라 컴퓨터의 시간대를 쓴다
                CronTrigger.from_crontab(agent.schedule, timezone=TIMEZONE),
                args=[runner.run_scheduled, agent.name],
                id=f"agent:{agent.name}",
                **kwargs,
            )
    for job in (
        runner.expire_approvals,
        runner.close_stale,
        runner.purge_checkpoints,
    ):
        scheduler.add_job(
            _quietly,
            IntervalTrigger(minutes=CLEANUP_MINUTES, timezone=TIMEZONE),
            args=[job],
            id=job.__name__,
        )
    if runner.send:
        scheduler.add_job(
            _quietly,
            IntervalTrigger(minutes=NOTIFY_MINUTES, timezone=TIMEZONE),
            args=[runner.send_notifications],
            id="send_notifications",
        )
    return scheduler
