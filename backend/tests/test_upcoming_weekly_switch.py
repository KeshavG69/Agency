"""The Monday scan for contracts about to end runs only for a company that turned it on."""
import pytest

from routers.organizations import OrgUpdateRequest
from tasks import upcoming_tasks as t
from utils import org_settings as os_


@pytest.mark.parametrize("saved,expected", [
    (None, False),                                      # no org document
    ({}, False),                                        # never touched
    ({"settings": {}}, False),
    ({"settings": {"upcoming_weekly": {}}}, False),
    ({"settings": {"upcoming_weekly": {"enabled": None}}}, False),
    ({"settings": {"upcoming_weekly": {"enabled": "yes"}}}, False),   # only a real True counts
    ({"settings": {"upcoming_weekly": {"enabled": False}}}, False),
    ({"settings": {"upcoming_weekly": {"enabled": True}}}, True),
])
def test_off_unless_saved_true(monkeypatch, saved, expected):
    monkeypatch.setattr(os_, "_org", lambda _id: saved)
    assert os_.org_settings("o1")["upcoming_weekly"] == {"enabled": expected}


def test_the_other_settings_keep_their_defaults(monkeypatch):
    monkeypatch.setattr(os_, "_org", lambda _id: {})
    s = os_.org_settings("o1")
    assert s["sam_feed"] == {"enabled": True, "agencies": []}
    assert s["task_flow"] == "capture"


class _Orgs:
    def __init__(self, ids):
        self.ids, self.query = ids, None

    def find(self, query, _fields):
        self.query = query
        return [{"_id": i} for i in self.ids]


class _Store:
    def __init__(self, busy=()):
        self.begun, self.busy = [], set(busy)

    def begin_scan(self, oid):
        self.begun.append(oid)
        return oid not in self.busy


def _wire(monkeypatch, ids, on, busy=()):
    """weekly() with Mongo, the store and the queue replaced: nothing real is read or written."""
    import auth.database as database

    orgs, store, queued = _Orgs(ids), _Store(busy), []

    class _Client:
        def get_database(self):
            return {"organizations": orgs}

    monkeypatch.setattr(database, "get_mongodb_client", lambda: _Client())
    monkeypatch.setattr(t, "get_upcoming_store", lambda: store)
    monkeypatch.setattr(t.scan_org, "delay", lambda oid: queued.append(oid))
    monkeypatch.setattr(os_, "_org", lambda oid: {"settings": {"upcoming_weekly": {"enabled": True}}}
                        if oid in on else {})
    return orgs, store, queued


def test_weekly_scans_only_the_company_that_turned_it_on(monkeypatch):
    orgs, store, queued = _wire(monkeypatch, ["a", "b", "c"], on={"b"})
    assert t.weekly() == {"started": 1, "skipped_off": 2}
    assert queued == ["b"]
    assert store.begun == ["b"]                       # an org that is off isn't even marked scanning
    assert orgs.query == {"uei": {"$nin": [None, ""]}}  # still only companies with a UEI


def test_weekly_scans_nobody_by_default(monkeypatch):
    _, store, queued = _wire(monkeypatch, ["a", "b"], on=set())
    assert t.weekly() == {"started": 0, "skipped_off": 2}
    assert queued == [] and store.begun == []


def test_weekly_does_not_double_start_a_scan_already_running(monkeypatch):
    _, _, queued = _wire(monkeypatch, ["a", "b"], on={"a", "b"}, busy={"a"})
    assert t.weekly() == {"started": 1, "skipped_off": 0}
    assert queued == ["b"]


def test_the_settings_request_accepts_the_switch():
    assert OrgUpdateRequest(upcoming_weekly={"enabled": True}).upcoming_weekly.enabled is True
    assert OrgUpdateRequest(upcoming_weekly={"enabled": False}).upcoming_weekly.enabled is False
    assert OrgUpdateRequest().upcoming_weekly is None     # other saves leave it alone
