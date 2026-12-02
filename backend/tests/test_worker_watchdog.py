"""When the watchdog restarts the worker, and when it must not. No Redis, no Celery.

    uv run pytest tests/test_worker_watchdog.py -q
"""
import json
import subprocess
import time
from pathlib import Path

import pytest

from utils import worker_watchdog as wd


class FakeRedis:
    def __init__(self, queued=0):
        self.queued, self.store = queued, {}

    def llen(self, _):
        return self.queued

    def set(self, k, v, ex=None):
        self.store[k] = v

    def get(self, k):
        return self.store.get(k)


@pytest.fixture(autouse=True)
def fresh_state():
    wd._state.update(last_start=time.time(), active=0, started=False)
    yield


def test_frozen_only_when_jobs_wait_a_slot_is_free_and_nothing_started():
    assert wd.frozen(queued=5, active=0, slots=15, idle_for=700, stall=600)
    assert not wd.frozen(queued=0, active=0, slots=15, idle_for=7000, stall=600)   # idle, nothing to do
    assert not wd.frozen(queued=5, active=15, slots=15, idle_for=7000, stall=600)  # busy, not frozen
    assert not wd.frozen(queued=5, active=0, slots=15, idle_for=300, stall=600)    # still in grace


def test_a_frozen_worker_is_stopped():
    stopped = []
    wd._state["last_start"] = time.time() - wd.STALL_SECONDS - 5
    wd.check_once(FakeRedis(queued=3), slots=15, exit_fn=lambda: stopped.append(True))
    assert stopped


def test_a_working_worker_is_left_alone():
    stopped = []
    wd.task_started()
    wd.check_once(FakeRedis(queued=3), slots=15, exit_fn=lambda: stopped.append(True))
    assert not stopped


def test_a_busy_worker_with_long_jobs_is_left_alone():
    stopped = []
    for _ in range(15):
        wd.task_started()
    wd._state["last_start"] = time.time() - wd.STALL_SECONDS * 3
    wd.check_once(FakeRedis(queued=40), slots=15, exit_fn=lambda: stopped.append(True))
    assert not stopped


def test_finishing_frees_a_slot():
    wd.task_started(); wd.task_started(); wd.task_finished()
    assert wd._state["active"] == 1
    wd.task_finished(); wd.task_finished()
    assert wd._state["active"] == 0  # never negative


def test_heartbeat_is_left_and_read_back():
    r = FakeRedis(queued=2)
    wd.task_started()
    wd.check_once(r, slots=15, exit_fn=lambda: None)
    seen = wd.read_heartbeat(r)
    assert seen["status"] == "ok" and seen["jobs_waiting"] == 2 and seen["jobs_running"] == 1


def test_heartbeat_reports_stale_when_jobs_wait_and_none_starts():
    r = FakeRedis()
    old = time.time() - wd.STALL_SECONDS - 60
    r.set(wd.HEARTBEAT_KEY, json.dumps({"at": time.time(), "queued": 4, "active": 0, "slots": 15,
                                        "last_task_started": old, "pid": 1}))
    assert wd.read_heartbeat(r)["status"] == "stale"


def test_no_heartbeat_is_unknown_not_ok():
    assert wd.read_heartbeat(FakeRedis())["status"] == "unknown"


def test_start_script_exits_when_one_process_dies(tmp_path):
    """start.sh's supervisor: one process ends -> the others are stopped and it exits 1."""
    script = (Path(__file__).resolve().parent.parent / "start.sh").read_text()
    body = script[script.index("supervise() {"):script.index("case \"$ROLE\" in")]
    test = tmp_path / "t.sh"
    test.write_text(body + '\nsupervise "sleep 1" "sleep 60"\n')
    t = time.time()
    done = subprocess.run(["sh", str(test)], capture_output=True, text=True, timeout=40)
    assert done.returncode == 1
    assert time.time() - t < 30  # didn't wait for the 60s process
    assert "exited: stopping the container" in done.stdout
