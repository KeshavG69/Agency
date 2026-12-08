"""The writer's start_helpers tool, with fake agents: no model, no network.

    uv run pytest tests/test_writer_helpers.py -q
"""
import threading
import time
from types import SimpleNamespace

import agent.writer_helpers as wh


class FakeAgent:
    calls = []
    running = 0
    peak = 0
    lock = threading.Lock()

    def __init__(self, name, **kw):
        self.name = name

    def run(self, task):
        with FakeAgent.lock:
            FakeAgent.running += 1
            FakeAgent.peak = max(FakeAgent.peak, FakeAgent.running)
            FakeAgent.calls.append(task)
        time.sleep(0.2)
        with FakeAgent.lock:
            FakeAgent.running -= 1
        if "boom" in task:
            raise RuntimeError("model down")
        return SimpleNamespace(content=f"Draft for: {task}")


def tool(monkeypatch, events):
    FakeAgent.calls, FakeAgent.running, FakeAgent.peak = [], 0, 0
    monkeypatch.setattr(wh, "Agent", FakeAgent)
    monkeypatch.setattr(wh, "library_tools", lambda *a, **k: [])
    monkeypatch.setattr(wh, "web_search_tool", lambda *a, **k: (lambda q: ""))
    monkeypatch.setattr(wh, "get_chat_llm_agno", lambda **k: None)
    return wh.helper_tool("org", None, "Nexagen", "profile", "SOLICITATION",
                          on_event=lambda kind, text, n: events.append((kind, text, n)))


def test_every_task_gets_a_helper_and_drafts_come_back_in_order(monkeypatch):
    events = []
    out = tool(monkeypatch, events)(["Q1. Vehicles?", "Q2. DevSecOps?", "Q3. Staffing?"])
    assert out.index("HELPER 1") < out.index("HELPER 2") < out.index("HELPER 3")
    assert "Draft for: Q2. DevSecOps?" in out
    assert [e for e in events if e[0] == "helper"] == [("helper", "Q1. Vehicles?", 1),
                                                       ("helper", "Q2. DevSecOps?", 2),
                                                       ("helper", "Q3. Staffing?", 3)]


def test_helpers_run_at_the_same_time(monkeypatch):
    t = time.monotonic()
    tool(monkeypatch, [])([f"Q{i}" for i in range(6)])
    assert FakeAgent.peak == 6
    assert time.monotonic() - t < 1.0  # six 0.2s helpers in parallel, not 1.2s in a row


def test_numbers_keep_counting_across_calls(monkeypatch):
    events = []
    start = tool(monkeypatch, events)
    start(["A", "B"])
    start(["C"])
    assert [n for k, _, n in events if k == "helper"] == [1, 2, 3]


def test_a_failed_helper_is_reported_to_the_writer_not_raised(monkeypatch):
    out = tool(monkeypatch, [])(["Q1 fine", "Q2 boom"])
    assert "Draft for: Q1 fine" in out
    assert "This helper failed. Write this part yourself." in out


def test_empty_tasks_do_nothing(monkeypatch):
    assert tool(monkeypatch, [])(["", "  "]) == "No tasks given."
    assert FakeAgent.calls == []
