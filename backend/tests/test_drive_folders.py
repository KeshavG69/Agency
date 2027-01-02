"""Google Drive allows two folders with one name, so each must be made by one caller at a time."""
import threading
import time

from utils import google_drive as g


class _Drive:
    """Drive in memory, slow enough that two callers overlap."""

    def __init__(self):
        self.made = []

    def child(self, parent, name, drive_id, account_id, folder):
        time.sleep(0.02)
        return next((f for f in self.made if f["name"] == name), None)

    def call(self, method, url, account_id, body=None):
        time.sleep(0.05)
        self.made.append({"id": f"id{len(self.made)}", "name": body["name"]})
        return self.made[-1]


class _Redis:
    locks: dict = {}
    kept: dict = {}

    def lock(self, key, timeout, blocking_timeout):
        return self.locks.setdefault(key, threading.Lock())

    def get(self, key):
        return self.kept.get(key)

    def set(self, key, value, ex=None):
        self.kept[key] = value


def _together(n):
    got = []
    ts = [threading.Thread(target=lambda: got.append(g.ensure_folder("bid", "Subcontractors", "acct")["id"])) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return got


def _set_up(monkeypatch, redis):
    _Redis.locks, _Redis.kept = {}, {}
    drive = _Drive()
    monkeypatch.setattr(g, "_child", drive.child)
    monkeypatch.setattr(g, "_call", drive.call)
    monkeypatch.setattr(g, "_redis", redis)
    return drive


def test_callers_at_the_same_moment_share_one_folder(monkeypatch):
    drive = _set_up(monkeypatch, _Redis)
    assert set(_together(6)) == {"id0"} and len(drive.made) == 1


def test_a_folder_is_still_made_when_redis_is_down(monkeypatch):
    def down():
        raise ConnectionError("no redis")

    drive = _set_up(monkeypatch, down)
    assert _together(1) == ["id0"] and len(drive.made) == 1


def test_different_folders_do_not_wait_for_each_other(monkeypatch):
    _set_up(monkeypatch, _Redis)
    with g._one_at_a_time("acct:bid:Response"):
        t = threading.Thread(target=g.ensure_folder, args=("bid", "Subcontractors", "acct"))
        t.start()
        t.join(2)
        assert not t.is_alive()


def test_a_folder_drive_has_not_listed_yet_is_not_made_twice(monkeypatch):
    """Drive's search can miss a folder for a moment after it is created."""
    drive = _set_up(monkeypatch, _Redis)
    monkeypatch.setattr(g, "_child", lambda *a, **k: None)  # the search never catches up
    assert set(_together(4)) == {"id0"} and len(drive.made) == 1
