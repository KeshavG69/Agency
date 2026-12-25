"""Upcoming bids — other firms' contracts that are about to end, kept apart from the pipeline.

Two collections, both keyed by organization:

    upcoming_profiles    one per company: its own past awards (the fit profile), the agencies
                         and contract sizes the scan uses, and the state of the last scan
    upcoming_contracts   one per expiring contract found by the latest scan
    upcoming_pursuits    one per contract somebody pressed Pursue on. It carries its OWN copy
                         of the contract, because a scan replaces `upcoming_contracts` and a
                         contract that drops out of the shortlist must not take the pursuit's
                         facts, steps and notes with it

They are NOT opportunities. Writing one into `opportunities` would start the Analyst and put
a card on Today for a contract nobody has decided to chase. A person moves one across later.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pymongo import ASCENDING, ReturnDocument, UpdateOne

from client.mongo import mongo_db

# A scan that has run this long has died with its worker; the next request may start another.
SCAN_TIMEOUT = timedelta(minutes=45)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class UpcomingStore:
    def __init__(self) -> None:
        db = mongo_db()
        self.profiles = db["upcoming_profiles"]
        self.contracts = db["upcoming_contracts"]
        self.pursuits = db["upcoming_pursuits"]

    # ---- the company's side -------------------------------------------------------------
    def profile(self, org: str) -> dict:
        return self.profiles.find_one({"organization_id": org}, {"_id": 0}) or {}

    def save_profile(self, org: str, fields: dict) -> None:
        self.profiles.update_one({"organization_id": org}, {"$set": fields}, upsert=True)

    # ---- the scan's state ---------------------------------------------------------------
    def begin_scan(self, org: str) -> bool:
        """Mark a scan as running. False when one already is (and has not timed out)."""
        cutoff = _now() - SCAN_TIMEOUT
        free = {"organization_id": org,
                "$or": [{"scan.status": {"$ne": "running"}}, {"scan.started_at": {"$lt": cutoff}}]}
        fields = {"scan.status": "running", "scan.started_at": _now(), "scan.step": "Starting",
                  "scan.message": None}
        if self.profiles.update_one(free, {"$set": fields}).modified_count:
            return True
        if self.profiles.count_documents({"organization_id": org}, limit=1):
            return False
        self.profiles.update_one({"organization_id": org}, {"$set": fields}, upsert=True)
        return True

    def scan_step(self, org: str, step: str) -> None:
        self.profiles.update_one({"organization_id": org}, {"$set": {"scan.step": step}})

    def end_scan(self, org: str, status: str, message: str | None = None, counts: dict | None = None) -> None:
        fields = {"scan.status": status, "scan.finished_at": _now(), "scan.message": message,
                  "scan.step": None}
        if counts is not None:
            fields["scan.counts"] = counts
        self.profiles.update_one({"organization_id": org}, {"$set": fields})

    # ---- the contracts ------------------------------------------------------------------
    def replace(self, org: str, rows: list[dict], scan_id: str) -> None:
        """Store this scan's rows and drop the previous scan's. A row a person dismissed stays
        dismissed: `status` is only ever set on first insert."""
        if rows:
            self.contracts.bulk_write([
                UpdateOne({"organization_id": org, "key": r["key"]},
                          {"$set": {**r, "scan_id": scan_id, "scanned_at": _now()},
                           "$setOnInsert": {"status": "open"}}, upsert=True)
                for r in rows
            ], ordered=False)
        self.contracts.delete_many({"organization_id": org, "scan_id": {"$ne": scan_id},
                                    "status": {"$ne": "dismissed"}})

    def rows(self, org: str) -> list[dict]:
        """The found contracts nobody has acted on: not hidden, and not being pursued. Pursued
        ones are left out by looking the pursuits up, not by a flag on the row, because a rescan
        writes the row again and a flag would not survive it."""
        taken = [p["key"] for p in self.pursuits.find({"organization_id": org}, {"key": 1})]
        cur = self.contracts.find({"organization_id": org, "status": {"$ne": "dismissed"},
                                   "key": {"$nin": taken}},
                                  {"_id": 0, "organization_id": 0, "scan_id": 0})
        return list(cur.sort([("end_date", ASCENDING)]))

    def row(self, org: str, key: str) -> dict | None:
        return self.contracts.find_one({"organization_id": org, "key": key},
                                       {"_id": 0, "organization_id": 0, "scan_id": 0})

    def dismiss(self, org: str, key: str) -> bool:
        return bool(self.contracts.update_one(
            {"organization_id": org, "key": key}, {"$set": {"status": "dismissed"}}).matched_count)


    # ---- pursuits ----------------------------------------------------------------------
    def start_pursuit(self, org: str, contract: dict, user_id: str, email: str) -> dict:
        """Create the pursuit for a contract, or return the one that exists. One per contract:
        the unique (org, key) index makes a double click a no-op, not a second pursuit."""
        now = _now()
        self.pursuits.update_one(
            {"organization_id": org, "key": contract["key"]},
            {"$setOnInsert": {"contract": contract, "status": "pursuing", "role": None, "steps": {},
                              "notes": [], "notices_dismissed": [], "linked_opportunity_id": None,
                              "owner_id": user_id, "owner_email": email, "created_at": now,
                              "updated_at": now}},
            upsert=True)
        return self.pursuit(org, contract["key"])  # type: ignore[return-value]

    def pursuit(self, org: str, key: str) -> dict | None:
        return self.pursuits.find_one({"organization_id": org, "key": key}, {"_id": 0})

    def list_pursuits(self, org: str, status: str | None = None) -> list[dict]:
        q: dict = {"organization_id": org}
        if status:
            q["status"] = status
        return list(self.pursuits.find(q, {"_id": 0}).sort([("contract.end_date", ASCENDING)]))

    def update_pursuit(self, org: str, key: str, update: dict) -> dict | None:
        """Apply a Mongo update to one pursuit and return it as it now stands."""
        update.setdefault("$set", {})["updated_at"] = _now()
        return self.pursuits.find_one_and_update(
            {"organization_id": org, "key": key}, update,
            projection={"_id": 0}, return_document=ReturnDocument.AFTER)

    def refresh_pursued(self, org: str, rows: list[dict]) -> None:
        """A scan saw these contracts again: bring each pursuit's own copy up to date (an end
        date that moved, a new amount). A contract the scan no longer lists keeps its last copy."""
        keys = [p["key"] for p in self.pursuits.find({"organization_id": org}, {"key": 1})]
        fresh = [r for r in rows if r["key"] in set(keys)]
        if fresh:
            self.pursuits.bulk_write([
                # Field by field, so a fact the pursuit holds and this scan did not look up
                # (which vehicle it is) is kept rather than wiped.
                UpdateOne({"organization_id": org, "key": r["key"]},
                          {"$set": {**{f"contract.{k}": v for k, v in r.items()},
                                    "updated_at": _now()}}) for r in fresh
            ], ordered=False)

    def delete_pursuit(self, org: str, key: str) -> bool:
        return bool(self.pursuits.delete_one({"organization_id": org, "key": key}).deleted_count)


_store: UpcomingStore | None = None


def get_upcoming_store() -> UpcomingStore:
    global _store
    if _store is None:
        _store = UpcomingStore()
    return _store
