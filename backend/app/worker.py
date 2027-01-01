"""Celery app for background tasks (mirrors the Kroolo/PriceIQ worker setup)."""
import utils.agno_patches  # noqa: F401  -- apply agno reasoning patch before any agent runs
from celery import Celery
from celery.schedules import crontab

from app.settings import settings

celery_app = Celery(
    "worker",
    broker=f"{settings.redis_base_url}/0",
    backend=f"{settings.redis_base_url}/1",
)

# Explicitly import task modules so they register (more reliable than autodiscovery).
import tasks.action_plan_tasks  # noqa: E402,F401
import tasks.agent_tasks  # noqa: E402,F401
import tasks.analyst_tasks  # noqa: E402,F401
import tasks.backfill_tasks  # noqa: E402,F401
import tasks.bid_mail_tasks  # noqa: E402,F401
import tasks.capability_tasks  # noqa: E402,F401
import tasks.market_tasks  # noqa: E402,F401
import tasks.package_tasks  # noqa: E402,F401
import tasks.pricing_tasks  # noqa: E402,F401
import tasks.capture_tasks  # noqa: E402,F401
import tasks.contacts_tasks  # noqa: E402,F401
import tasks.contract_tasks  # noqa: E402,F401
import tasks.library_tasks  # noqa: E402,F401
import tasks.crm_tasks  # noqa: E402,F401
import tasks.mail_sweep_tasks  # noqa: E402,F401
import tasks.mail_tasks  # noqa: E402,F401
import tasks.manual_upload_tasks  # noqa: E402,F401
import tasks.notify_tasks  # noqa: E402,F401
import tasks.proposal_tasks  # noqa: E402,F401
import tasks.relationship_tasks  # noqa: E402,F401
import tasks.requirements_tasks  # noqa: E402,F401
import tasks.resync_tasks  # noqa: E402,F401
import tasks.sam_radar_tasks  # noqa: E402,F401
import tasks.sam_document_tasks  # noqa: E402,F401
import tasks.sharepoint_tasks  # noqa: E402,F401
import tasks.subcontractor_tasks  # noqa: E402,F401
import tasks.upcoming_tasks  # noqa: E402,F401

celery_app.autodiscover_tasks(packages=["tasks"], force=True)

# Restart the worker if it stops taking jobs (utils/worker_watchdog.py: the 6-day freeze of
# 2026-11-25). Only in a worker process: beat and the web server import this module too.
from celery.signals import task_postrun, task_prerun, worker_ready  # noqa: E402

from utils import worker_watchdog  # noqa: E402

task_prerun.connect(worker_watchdog.task_started, weak=False)
task_postrun.connect(worker_watchdog.task_finished, weak=False)
worker_ready.connect(lambda **_: worker_watchdog.start(), weak=False)


celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    # --- connection resilience -------------------------------------------------
    # Railway's Redis proxy drops idle TCP sockets after ~15 min, which surfaces as
    # "Connection reset by peer" tracebacks in the worker. A periodic health-check
    # ping keeps the idle socket warm (and detects a drop proactively); keepalive +
    # retry_on_timeout ride out transient blips; retry-on-startup avoids a boot race;
    # and cancel-long-running-tasks makes an in-flight task safe (re-queued cleanly)
    # if a drop does happen mid-run — e.g. the ~217 MB SAM.gov bulk download.
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "socket_keepalive": True,
        "health_check_interval": 30,
        "retry_on_timeout": True,
    },
    result_backend_transport_options={
        "socket_keepalive": True,
        "health_check_interval": 30,
        "retry_on_timeout": True,
    },
    redis_socket_keepalive=True,
    redis_retry_on_timeout=True,
    redis_backend_health_check_interval=30,
    worker_cancel_long_running_tasks_on_connection_loss=True,
)

# Scheduled jobs (run by `celery -A app.worker beat`). SAM.gov refreshes ~once a
# day (~03:30 GMT) and has no webhooks, so a single daily poll is the right cadence.
# 11:00 UTC = a few hours after the refresh, so the day's notices are all present.
# Trigger manually for testing:  celery -A app.worker call sam_radar.daily_scan
celery_app.conf.beat_schedule = {
    "sam-radar-daily-scan": {
        "task": "sam_radar.daily_scan",
        "schedule": crontab(hour=11, minute=0),
    },
    # Refresh SharePoint structure once a day (contacts are user-refreshed, not auto-synced).
    "daily-resync": {
        "task": "resync.daily",
        "schedule": crontab(hour=8, minute=0),
    },
    # The agent to-do list: lease whatever is DUE and run it. This is the third way work
    # starts (besides the daily clock and a human clicking) — it is what lets the system
    # finish things it noticed earlier: research a company the free dataset didn't know,
    # re-judge a "Watch" opportunity when its recheck date arrives. Usually a no-op. Hourly:
    # nothing on the list is urgent ("Prep this call" runs straight away, not through here).
    "agent-task-tick": {
        "task": "agent_tasks.tick",
        "schedule": crontab(minute=0),
    },
    # One pass over each mailbox's recent tail. Yields signature blocks (job titles and
    # phone numbers, free) AND the corr_count / last_contact signal the Relation agent is
    # already instructed to rank on but which is currently always zero. 07:00, before the
    # SharePoint resync and well before the SAM.gov scan.
    "mail-sweep-daily": {
        "task": "mail_sweep.daily",
        "schedule": crontab(hour=7, minute=0),
    },
    # The relationship engine: sweep each network for warm contacts going quiet and live
    # personal hooks, draft the outreach, gate it, and leave open nudges for the action plan
    # to surface. 09:00 — AFTER the mail sweep (so personal facts and last_contact are fresh)
    # and before the action plan, so the morning's nudges land on the SAME day's Today list.
    "relationship-sweep-daily": {
        "task": "relationship.daily",
        "schedule": crontab(hour=9, minute=0),
    },
    # The human to-do list: for every pursuit, what does a person owe it, and on what day —
    # worked backwards from the response deadline. 12:00 is an hour after the SAM.gov scan,
    # so the morning's new notices are already ingested and land on the SAME day's list
    # instead of waiting until tomorrow. Cheap (no model, a few dozen queries per org) and
    # idempotent, so the event-driven replans below can run as often as they like on top.
    "action-plan-daily": {
        "task": "action_plan.daily",
        "schedule": crontab(hour=12, minute=0),
    },
    # Contracts about to end at the agencies each company sells to, scored against its own past
    # awards. Weekly, because end dates move slowly and the public guide this follows is weekly.
    # Monday 10:00, before the SAM.gov scan, so the week opens with it.
    # Each contract being pursued: has its re-bid appeared, was it extended, was the work
    # awarded again? Daily, 11:30, after the SAM.gov scan and before the day's plan is built.
    "upcoming-check-pursuits": {
        "task": "upcoming.check_pursuits",
        "schedule": crontab(hour=11, minute=30),
    },
    "upcoming-weekly": {
        "task": "upcoming.weekly",
        "schedule": crontab(hour=10, minute=0, day_of_week=1),
    },
}
# A run the worker hasn't started within the hour is dropped. Without this, beat keeps
# queueing while the worker is down, and on restart the worker runs the whole backlog, a
# day's daily jobs included, at once and ahead of anything a person just asked for.
for _job in celery_app.conf.beat_schedule.values():
    _job.setdefault("options", {})["expires"] = 60 * 60
if not settings.SAM_DAILY_SCAN_ENABLED:
    del celery_app.conf.beat_schedule["sam-radar-daily-scan"]
