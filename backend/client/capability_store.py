"""One capability matrix per opportunity (collection `capability_matrices`)."""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from pymongo import ReturnDocument

from client.mongo import mongo_db

BUILDING, READY, FAILED = "building", "ready", "failed"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CapabilityStore:
    def __init__(self) -> None:
        self.rows = mongo_db(tz_aware=True)["capability_matrices"]

    def _key(self, organization_id: str, opportunity_id: str) -> dict:
        return {"organization_id": organization_id, "opportunity_id": opportunity_id}

    def get(self, organization_id: str, opportunity_id: str) -> Optional[dict]:
        return self.rows.find_one(self._key(organization_id, opportunity_id), {"_id": 0})

    def _set(self, organization_id: str, opportunity_id: str, fields: dict) -> Optional[dict]:
        return self.rows.find_one_and_update(
            self._key(organization_id, opportunity_id),
            {"$set": {**fields, "updated_at": _now()},
             "$setOnInsert": {"created_at": _now()}},
            upsert=True, projection={"_id": 0}, return_document=ReturnDocument.AFTER,
        )

    def mark_building(self, organization_id: str, opportunity_id: str) -> Optional[dict]:
        # The last matrix stays visible while a new one is built.
        return self._set(organization_id, opportunity_id, {"status": BUILDING, "error": None})

    def mark_failed(self, organization_id: str, opportunity_id: str, error: str) -> None:
        self._set(organization_id, opportunity_id, {"status": FAILED, "error": error[:500]})

    def save(self, organization_id: str, opportunity_id: str, areas: list[dict], contacts: list[dict],
             stats: dict) -> Optional[dict]:
        return self._set(organization_id, opportunity_id, {
            "status": READY, "error": None, "areas": areas, "contacts": contacts, "stats": stats,
            "built_at": _now(),
        })

    def set_partners(self, organization_id: str, opportunity_id: str, cover: dict[str, dict]) -> Optional[dict]:
        """Mark the gaps a subcontractor covers (and clear the marks that no longer hold). The
        scores stay as they are: see agent.capability_agent.partner_cover."""
        row = self.get(organization_id, opportunity_id)
        if not row or not row.get("areas"):
            return row
        n = 0
        for area in row["areas"]:
            for r in area.get("requirements") or []:
                got = cover.get(r.get("id")) if r.get("score", 5) <= 3 else None
                r["partner"], r["partner_why"] = (got["partner"], got["why"]) if got else (None, None)
                n += bool(got) and r.get("score", 5) <= 2  # the headline counts gaps covered
        stats = {**(row.get("stats") or {}), "covered_by_partner": n}
        return self._set(organization_id, opportunity_id, {"areas": row["areas"], "stats": stats})

    def set_file(self, organization_id: str, opportunity_id: str, file: dict | None,
                 file_error: str | None = None) -> None:
        self._set(organization_id, opportunity_id, {"file": file, "file_error": file_error})


_store: CapabilityStore | None = None
_lock = threading.Lock()


def get_capability_store() -> CapabilityStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = CapabilityStore()
    return _store
