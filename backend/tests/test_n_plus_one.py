"""The four loops that asked the database once per item now ask once per batch."""
from bson import ObjectId


class _Coll:
    """A tiny in-memory stand-in that counts round trips."""

    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.finds = self.writes = 0

    def find(self, q, proj=None, **kw):
        self.finds += 1

        def ok(d):
            for k, v in q.items():
                if isinstance(v, dict) and "$in" in v:
                    if d.get(k) not in v["$in"]:
                        return False
                elif d.get(k) != v:
                    return False
            return True
        return [dict(d) for d in self.docs if ok(d)]

    def bulk_write(self, ops, ordered=True):
        self.writes += 1
        for op in ops:
            body = op._doc if hasattr(op, "_doc") else None
            if body is not None and "_id" in body and not hasattr(op, "_filter"):
                self.docs.append(dict(body))
            else:
                for d in self.docs:
                    if d["_id"] == op._filter["_id"]:
                        d.update(op._doc["$set"])


def _opp(**kw):
    from models.opportunity import Opportunity

    return Opportunity(**{"title": "T", **kw})


def _store(coll):
    from client.crm_store import CRMStore

    s = CRMStore.__new__(CRMStore)
    s.opps = coll
    return s


def test_a_batch_of_notices_is_two_lookups_and_one_write_not_two_trips_each():
    old_id = ObjectId()
    coll = _Coll([{"_id": old_id, "organization_id": "org", "solicitation_number": "S1", "stage": "Bid",
                   "contract_vehicle": "OASIS+", "title": "old"}])
    store = _store(coll)
    out = store.upsert_opportunities([
        _opp(solicitation_number="S1", title="refreshed"),          # exists: updated
        _opp(solicitation_number="S2", title="new"),                # new: created
        _opp(notice_id="N1", title="by notice"),                    # new, matched by notice id
        _opp(solicitation_number="S2", title="new again"),          # same notice twice in the batch
    ], "org")
    assert [o[0] for o in out] == ["updated", "created", "created", "updated"]
    assert out[0][1] == str(old_id) and out[3][1] == out[1][1]
    assert coll.finds == 2 and coll.writes == 1                     # not 8 round trips
    kept = next(d for d in coll.docs if d["_id"] == old_id)
    assert kept["title"] == "refreshed" and kept["stage"] == "Bid"  # a person's stage is not reset
    assert kept["contract_vehicle"] == "OASIS+"                     # nor a field only a person sets
    s2 = [d for d in coll.docs if d.get("solicitation_number") == "S2"]
    assert len(s2) == 1 and s2[0]["title"] == "new again" and s2[0]["stage"] == "Discover"


def test_a_refused_batch_is_written_one_at_a_time(monkeypatch):
    coll = _Coll()
    coll.bulk_write = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("duplicate key"))
    store = _store(coll)
    monkeypatch.setattr(type(store), "upsert_opportunity", lambda self, o, org: ("created", "x" + o.solicitation_number))
    assert store.upsert_opportunities([_opp(solicitation_number="A"), _opp(solicitation_number="B")], "org") == [
        ("created", "xA"), ("created", "xB")]


def test_many_library_files_are_read_in_batches_not_one_query_each():
    from client.library_store import LibraryStore

    coll = _Coll([{"organization_id": "org", "item_id": f"f{n}", "source_text": f"text {n}"} for n in range(60)])
    store = LibraryStore.__new__(LibraryStore)
    store.docs = coll
    got = store.source_texts("org", [f"f{n}" for n in range(60)] + ["f1"])
    assert len(got) == 60 and got["f7"] == "text 7"
    assert coll.finds == 3                                           # 60 files, 25 at a time


def test_picked_bids_are_loaded_in_one_query_and_another_orgs_are_left_out():
    a, b, c = ObjectId(), ObjectId(), ObjectId()
    coll = _Coll([{"_id": a, "organization_id": "org", "title": "A"}, {"_id": b, "organization_id": "org", "title": "B"},
                  {"_id": c, "organization_id": "other", "title": "C"}])
    got = list(_store(coll).opportunities_in([str(b), "not-an-id", str(c), str(a)], "org"))
    assert [g["title"] for g in got] == ["B", "A"] and coll.finds == 1
