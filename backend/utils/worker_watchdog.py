"""Worker watchdog — restart the Celery worker when it stops taking jobs.

WHY. On 2026-11-25 Railway's Redis dropped the connection for a minute. The worker logged that it
reconnected, then never started another job: six days of document writes, library analysis and
daily agents queued up and nothing ran. The process was alive (so nothing restarted it), the web
server kept answering, and nobody noticed until a write sat on "waiting to write".

WHAT. A thread inside the worker process, independent of the part that takes jobs, looks every
minute at three things:

    jobs waiting in the queue         (Redis list length)
    jobs running right now            (counted from Celery's task start / finish signals)
    when this worker last started one

If jobs are waiting, a slot is free, and nothing has started for STALL_SECONDS, the worker is
frozen: the watchdog logs it and exits the process. start.sh then stops the container and Railway
starts a fresh one, which picks up the waiting jobs. A worker that is merely busy (every slot
running long writes) is never restarted. If Redis can't be reached, it does nothing: that is an
outage, not a frozen worker, and Celery already reconnects.

Each check also leaves a heartbeat in Redis, which /api/health/worker reads, so anyone can see
from a browser when the worker last took a job.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

HEARTBEAT_KEY = "collecct:worker:heartbeat"
QUEUE = "celery"
CHECK_SECONDS = 60
STALL_SECONDS = int(os.environ.get("WORKER_STALL_SECONDS", "600"))

_lock = threading.Lock()
_state = {"last_start": time.time(), "active": 0, "started": False}


def task_started(**_) -> None:
    with _lock:
        _state["last_start"] = time.time()
        _state["active"] += 1


def task_finished(**_) -> None:
    with _lock:
        _state["active"] = max(0, _state["active"] - 1)


def frozen(queued: int, active: int, slots: int, idle_for: float, stall: float = STALL_SECONDS) -> bool:
    """Jobs wait, a slot is free, and none has started for `stall` seconds."""
    return queued > 0 and active < slots and idle_for >= stall


def _redis():
    import redis

    from app.settings import settings

    return redis.Redis.from_url(f"{settings.redis_base_url}/0", socket_timeout=10, socket_connect_timeout=10)


def check_once(client, slots: int, now: float | None = None, exit_fn=None) -> dict:
    """One look. Returns what it saw; calls `exit_fn` (default: end the process) when frozen."""
    now = now or time.time()
    with _lock:
        active, last_start = _state["active"], _state["last_start"]
    queued = int(client.llen(QUEUE))
    idle_for = now - last_start
    seen = {"at": now, "queued": queued, "active": active, "slots": slots,
            "last_task_started": last_start, "pid": os.getpid()}
    try:
        client.set(HEARTBEAT_KEY, json.dumps(seen), ex=STALL_SECONDS * 3)
    except Exception:  # noqa: BLE001
        pass
    if frozen(queued, active, slots, idle_for):
        logger.critical("Watchdog: no job started for %.0f min while %d wait and %d/%d slots are busy: "
                        "restarting the worker", idle_for / 60, queued, active, slots)
        (exit_fn or _exit)()
    return seen


def _exit() -> None:
    for h in logging.getLogger().handlers:  # get the line out before the process goes
        try:
            h.flush()
        except Exception:  # noqa: BLE001
            pass
    os._exit(1)  # not sys.exit: a frozen worker may never unwind; start.sh restarts the container


def _loop(slots: int) -> None:
    client = None
    while True:
        time.sleep(CHECK_SECONDS)
        try:
            client = client or _redis()
            check_once(client, slots)
        except Exception as exc:  # noqa: BLE001 — Redis unreachable: an outage, not a freeze
            client = None
            logger.warning("Watchdog: couldn't check the queue (%s)", type(exc).__name__)


def start(slots: int | None = None) -> None:
    """Start the watchdog once per worker process."""
    with _lock:
        if _state["started"]:
            return
        _state["started"] = True
        _state["last_start"] = time.time()  # a fresh worker gets the full grace period
    slots = slots or int(os.environ.get("CELERY_CONCURRENCY", "15"))
    threading.Thread(target=_loop, args=(slots,), name="worker-watchdog", daemon=True).start()
    logger.info("Watchdog: watching the worker (restart after %d min with jobs waiting and none started)",
                STALL_SECONDS // 60)


def read_heartbeat(client=None) -> dict:
    """What /api/health/worker shows: when the worker last checked in and last started a job."""
    try:
        raw = (client or _redis()).get(HEARTBEAT_KEY)
    except Exception:  # noqa: BLE001
        return {"status": "unknown", "detail": "Couldn't reach Redis."}
    if not raw:
        return {"status": "unknown", "detail": "No worker has checked in recently."}
    seen = json.loads(raw)
    now = time.time()
    age, idle = now - seen["at"], now - seen["last_task_started"]
    stale = age > CHECK_SECONDS * 3 or frozen(seen["queued"], seen["active"], seen["slots"], idle)
    return {"status": "stale" if stale else "ok", "checked_in_seconds_ago": round(age),
            "last_job_started_seconds_ago": round(idle), "jobs_waiting": seen["queued"],
            "jobs_running": seen["active"]}
