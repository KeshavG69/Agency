"""One bid package per opportunity (collection `bid_packages`): the rounds as read, the master
plan, and the review of what was written: the scorecard and what only the company can supply.
The documents themselves are checklist items (client/requirements_store.py), so the preview,
the chat and paragraph edits work on every one of them.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from client.mongo import mongo_db

BUILDING, READY, FAILED = "building", "ready", "failed"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PackageStore:
    def __init__(self) -> None:
        self.rows = mongo_db(tz_aware=True)["bid_packages"]
        self.rows.create_index([("organization_id", 1), ("opportunity_id", 1)], unique=True)

    def _key(self, organization_id: str, opportunity_id: str) -> dict:
        return {"organization_id": organization_id, "opportunity_id": opportunity_id}

    def get(self, organization_id: str, opportunity_id: str, full: bool = False) -> Optional[dict]:
        """The package as the screens need it. `full` adds the master plan's text for the writers."""
        hide = {"_id": 0} if full else {"_id": 0, "plan_text": 0}
        return self.rows.find_one(self._key(organization_id, opportunity_id), hide)

    def set(self, organization_id: str, opportunity_id: str, fields: dict) -> Optional[dict]:
        return self.rows.find_one_and_update(
            self._key(organization_id, opportunity_id),
            {"$set": {**fields, "updated_at": _now()}, "$setOnInsert": {"created_at": _now()}},
            upsert=True, projection={"_id": 0, "plan_text": 0}, return_document=ReturnDocument.AFTER,
        )

    def mark_building(self, organization_id: str, opportunity_id: str, stage: str) -> Optional[dict]:
        # The last scorecard stays on screen while a new package is built.
        return self.set(organization_id, opportunity_id,
                        {"status": BUILDING, "stage": stage, "error": None, "stage_at": _now()})

    def claim_build(self, organization_id: str, opportunity_id: str, stage: str) -> bool:
        """Mark the package as building only if no build has it already, in one step, so two
        clicks that land together start one build and not two."""
        try:
            r = self.rows.update_one(
                {**self._key(organization_id, opportunity_id), "status": {"$ne": BUILDING},
                 "plan_status": {"$ne": BUILDING}},
                {"$set": {"status": BUILDING, "stage": stage, "error": None, "stage_at": _now(),
                          "updated_at": _now()},
                 "$setOnInsert": {"created_at": _now()}},
                upsert=True,
            )
        except DuplicateKeyError:  # a row exists and is already building
            return False
        return bool(r.modified_count or r.upserted_id)

    # ---- the solution on its own (the Solution tab) ---------------------------------------
    # The plan has its own status, apart from the package's: settling a plan is a few minutes
    # and writes no document, so it must never show as "writing every document", and a plan run
    # that fails must not mark a finished package as failed.

    def claim_plan(self, organization_id: str, opportunity_id: str, stage: str) -> bool:
        """Mark the plan as being settled, only if neither a plan run nor a build has the bid."""
        try:
            r = self.rows.update_one(
                {**self._key(organization_id, opportunity_id), "status": {"$ne": BUILDING},
                 "plan_status": {"$ne": BUILDING}},
                {"$set": {"plan_status": BUILDING, "plan_stage": stage, "plan_error": None,
                          "plan_stage_at": _now(), "updated_at": _now()},
                 "$setOnInsert": {"created_at": _now()}},
                upsert=True,
            )
        except DuplicateKeyError:  # a row exists and something is already running on it
            return False
        return bool(r.modified_count or r.upserted_id)

    def plan_stage(self, organization_id: str, opportunity_id: str, stage: str) -> None:
        self.set(organization_id, opportunity_id, {"plan_stage": stage, "plan_stage_at": _now()})

    def plan_done(self, organization_id: str, opportunity_id: str, error: str | None = None) -> None:
        self.set(organization_id, opportunity_id, {
            "plan_status": FAILED if error else READY, "plan_stage": None,
            "plan_error": error[:500] if error else None})

    def edit_plan(self, organization_id: str, opportunity_id: str, fields: dict) -> bool:
        """Save a person's changes to the plan, unless something is running on the bid: a build
        reads the plan as it starts, so a change landing mid-build would be half used."""
        r = self.rows.update_one(
            {**self._key(organization_id, opportunity_id), "status": {"$ne": BUILDING},
             "plan_status": {"$ne": BUILDING}, "plan": {"$exists": True}},
            {"$set": {**fields, "updated_at": _now()}},
        )
        return bool(r.matched_count)

    def stage(self, organization_id: str, opportunity_id: str, stage: str) -> None:
        self.set(organization_id, opportunity_id, {"stage": stage, "stage_at": _now()})

    def mark_failed(self, organization_id: str, opportunity_id: str, error: str) -> None:
        self.set(organization_id, opportunity_id, {"status": FAILED, "error": error[:500], "stage": None})


_store: PackageStore | None = None
_lock = threading.Lock()


def get_package_store() -> PackageStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = PackageStore()
    return _store
