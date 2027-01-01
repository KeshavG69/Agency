"""One market intelligence section per opportunity (collection `market_intel`)."""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from pymongo import ReturnDocument

from client.mongo import mongo_db

BUILDING, READY, FAILED = "building", "ready", "failed"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MarketStore:
    def __init__(self) -> None:
        self.rows = mongo_db(tz_aware=True)["market_intel"]

    def _key(self, organization_id: str, opportunity_id: str) -> dict:
        return {"organization_id": organization_id, "opportunity_id": opportunity_id}

    def get(self, organization_id: str, opportunity_id: str) -> Optional[dict]:
        return self.rows.find_one(self._key(organization_id, opportunity_id), {"_id": 0})

    def _set(self, organization_id: str, opportunity_id: str, fields: dict) -> Optional[dict]:
        return self.rows.find_one_and_update(
            self._key(organization_id, opportunity_id),
            {"$set": {**fields, "updated_at": _now()}, "$setOnInsert": {"created_at": _now()}},
            upsert=True, projection={"_id": 0}, return_document=ReturnDocument.AFTER)

    def mark_building(self, organization_id: str, opportunity_id: str) -> Optional[dict]:
        # The last section stays on screen while a new one is researched.
        return self._set(organization_id, opportunity_id, {"status": BUILDING, "error": None, "started_at": _now()})

    def mark_failed(self, organization_id: str, opportunity_id: str, error: str) -> None:
        self._set(organization_id, opportunity_id, {"status": FAILED, "error": error[:500]})

    def save(self, organization_id: str, opportunity_id: str, intel: dict) -> Optional[dict]:
        return self._set(organization_id, opportunity_id, {**intel, "status": READY, "error": None, "built_at": _now()})


_store: MarketStore | None = None
_lock = threading.Lock()


def get_market_store() -> MarketStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = MarketStore()
    return _store
