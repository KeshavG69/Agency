"""The companies teaming with us on a bid (collection `bid_subcontractors`), one row each: who
they are, what they will do, the people they bring, and where their teaming agreement stands.
People type these in. Nothing here is proven by the library, and the writers are told so.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

from client.mongo import mongo_db

AGREEMENTS = ("not_started", "sent", "in_review", "signed")
_HIDE = {"_id": 0}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SubcontractorStore:
    def __init__(self) -> None:
        self.rows = mongo_db(tz_aware=True)["bid_subcontractors"]
        self.rows.create_index([("organization_id", 1), ("opportunity_id", 1), ("created_at", 1)])
        self.rows.create_index([("organization_id", 1), ("id", 1)])
        self.docs = mongo_db(tz_aware=True)["bid_subcontractor_docs"]
        self.docs.create_index([("organization_id", 1), ("opportunity_id", 1), ("sub_id", 1), ("item_id", 1)],
                               unique=True)

    def _key(self, organization_id: str, opportunity_id: str) -> dict:
        return {"organization_id": organization_id, "opportunity_id": opportunity_id}

    def list(self, organization_id: str, opportunity_id: str) -> list[dict]:
        return list(self.rows.find(self._key(organization_id, opportunity_id), _HIDE).sort("created_at", 1))

    def get(self, organization_id: str, opportunity_id: str, sub_id: str) -> Optional[dict]:
        return self.rows.find_one({**self._key(organization_id, opportunity_id), "id": sub_id}, _HIDE)

    def add(self, organization_id: str, opportunity_id: str, fields: dict, by_email: str | None) -> dict:
        row = {**self._key(organization_id, opportunity_id), "id": uuid.uuid4().hex[:12],
               "agreement": "not_started", **fields, "folder": None,
               "created_by": by_email, "created_at": _now(), "updated_at": _now()}
        self.rows.insert_one(dict(row))
        return row

    def edit(self, organization_id: str, opportunity_id: str, sub_id: str, fields: dict) -> Optional[dict]:
        self.rows.update_one({**self._key(organization_id, opportunity_id), "id": sub_id},
                             {"$set": {**fields, "updated_at": _now()}})
        return self.get(organization_id, opportunity_id, sub_id)

    def remove(self, organization_id: str, opportunity_id: str, sub_id: str) -> bool:
        return bool(self.rows.delete_one({**self._key(organization_id, opportunity_id), "id": sub_id}).deleted_count)

    # --- the documents a person uploaded for a subcontractor, and what they say ---
    def add_doc(self, organization_id: str, opportunity_id: str, sub_id: str, doc: dict) -> None:
        """One uploaded file. The same file uploaded again replaces its row, and is read again."""
        self.docs.update_one(
            {"organization_id": organization_id, "opportunity_id": opportunity_id, "sub_id": sub_id,
             "item_id": doc["item_id"]},
            {"$set": {**doc, "text": None, "read_note": None, "uploaded_at": _now()}}, upsert=True)

    def list_docs(self, organization_id: str, opportunity_id: str, sub_id: str, with_text: bool = False) -> list[dict]:
        hide = _HIDE if with_text else {**_HIDE, "text": 0}
        return list(self.docs.find({"organization_id": organization_id, "opportunity_id": opportunity_id,
                                    "sub_id": sub_id}, hide).sort("uploaded_at", 1))

    def docs_by_sub(self, organization_id: str, opportunity_id: str) -> dict[str, list[dict]]:
        """{subcontractor id: its files (name and size read, never the text)} for a whole bid."""
        out: dict[str, list[dict]] = {}
        for d in self.docs.find({"organization_id": organization_id, "opportunity_id": opportunity_id},
                                {"_id": 0, "sub_id": 1, "name": 1, "chars": 1}).sort("uploaded_at", 1):
            out.setdefault(d["sub_id"], []).append(d)
        return out

    def set_doc_text(self, organization_id: str, sub_id: str, item_id: str, text: str | None, note: str | None) -> None:
        self.docs.update_one({"organization_id": organization_id, "sub_id": sub_id, "item_id": item_id},
                             {"$set": {"text": text, "chars": len(text or ""), "read_note": note, "read_at": _now()}})

    def remove_docs(self, organization_id: str, opportunity_id: str, sub_id: str) -> None:
        self.docs.delete_many({"organization_id": organization_id, "opportunity_id": opportunity_id, "sub_id": sub_id})

    def claim_research(self, organization_id: str, opportunity_id: str, sub_id: str, stale_before: datetime) -> bool:
        """Mark the subcontractor as being researched unless a run already has it (one that has
        not moved since `stale_before` died with its worker)."""
        r = self.rows.update_one(
            {**self._key(organization_id, opportunity_id), "id": sub_id,
             "$or": [{"research": {"$ne": "running"}}, {"research_at": {"$lt": stale_before}},
                     {"research_at": {"$exists": False}}]},
            {"$set": {"research": "running", "research_note": None, "research_at": _now()}})
        return bool(r.modified_count)

    def for_organization(self, organization_id: str) -> list[dict]:
        """Every subcontractor on every bid of the company, for matching mail to a bid."""
        return list(self.rows.find({"organization_id": organization_id}, _HIDE))


_store: Optional[SubcontractorStore] = None
_lock = threading.Lock()


def get_subcontractor_store() -> SubcontractorStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = SubcontractorStore()
    return _store
