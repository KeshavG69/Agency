"""Mail that belongs to a bid (collection `bid_mail`): one row per message, per bid, per mailbox.

Only a pointer is kept: who, when, the subject, the first lines, and the link that opens the mail
in Outlook. The body stays in the mailbox. A row is seen only by the person whose mailbox it came
from. A row a person removed stays, marked, so the next look does not put it back.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Optional

from pymongo.errors import DuplicateKeyError

from client.mongo import mongo_db

_HIDE = {"_id": 0}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class BidMailStore:
    def __init__(self) -> None:
        db = mongo_db(tz_aware=True)
        self.rows = db["bid_mail"]
        self.scans = db["bid_mail_scans"]
        self.rows.create_index([("employee_email", 1), ("message_id", 1), ("opportunity_id", 1)], unique=True)
        self.rows.create_index([("organization_id", 1), ("opportunity_id", 1), ("employee_email", 1),
                                ("received_at", -1)])
        self.rows.create_index([("employee_email", 1), ("conversation_id", 1)])
        self.scans.create_index([("employee_email", 1), ("opportunity_id", 1)], unique=True)

    def add(self, organization_id: str, employee_email: str, opportunity_id: str, msg: dict, reason: str,
            sure: bool, subcontractor_id: str | None = None) -> bool:
        """True when the mail is new on this bid. One already there, removed ones included, is left."""
        try:
            self.rows.insert_one({
                "organization_id": organization_id, "employee_email": employee_email,
                "opportunity_id": opportunity_id, "message_id": msg["message_id"],
                "conversation_id": msg.get("conversation_id"), "sender_email": msg.get("sender_email"),
                "sender_name": msg.get("sender_name"), "recipients": (msg.get("recipients") or [])[:20],
                "subject": (msg.get("subject") or "")[:300], "snippet": (msg.get("snippet") or "")[:280],
                "received_at": msg.get("received_at"), "web_link": msg.get("web_link"),
                "reason": reason, "sure": bool(sure), "subcontractor_id": subcontractor_id,
                "removed": False, "created_at": _now(),
            })
            return True
        except DuplicateKeyError:
            return False

    def list(self, organization_id: str, opportunity_id: str, employee_email: str) -> list[dict]:
        return list(self.rows.find(
            {"organization_id": organization_id, "opportunity_id": opportunity_id,
             "employee_email": employee_email, "removed": {"$ne": True}}, _HIDE,
        ).sort("received_at", -1).limit(300))

    def threads(self, employee_email: str, conversation_ids: list[str]) -> dict[str, list[str]]:
        """conversation id -> the bids a person's mailbox already has it on, for sure."""
        ids = [c for c in set(conversation_ids) if c]
        if not ids:
            return {}
        out: dict[str, list[str]] = {}
        for r in self.rows.find({"employee_email": employee_email, "conversation_id": {"$in": ids},
                                 "sure": True, "removed": {"$ne": True}},
                                {"conversation_id": 1, "opportunity_id": 1}):
            bids = out.setdefault(r["conversation_id"], [])
            if r["opportunity_id"] not in bids:
                bids.append(r["opportunity_id"])
        return out

    def remove(self, organization_id: str, opportunity_id: str, employee_email: str, message_id: str) -> bool:
        r = self.rows.update_one({"organization_id": organization_id, "opportunity_id": opportunity_id,
                                  "employee_email": employee_email, "message_id": message_id},
                                 {"$set": {"removed": True, "removed_at": _now()}})
        return bool(r.matched_count)

    def keep(self, organization_id: str, opportunity_id: str, employee_email: str, message_id: str) -> bool:
        """A person says the mail belongs here: it is sure on this bid, and off the others it was
        only guessed onto."""
        r = self.rows.update_one({"organization_id": organization_id, "opportunity_id": opportunity_id,
                                  "employee_email": employee_email, "message_id": message_id},
                                 {"$set": {"sure": True, "removed": False, "kept_at": _now()}})
        if not r.matched_count:
            return False
        self.rows.update_many({"organization_id": organization_id, "employee_email": employee_email,
                               "message_id": message_id, "opportunity_id": {"$ne": opportunity_id},
                               "sure": False},
                              {"$set": {"removed": True, "removed_at": _now()}})
        return True

    # --- looking through the mailbox for one bid ---
    def scan(self, employee_email: str, opportunity_id: str) -> Optional[dict]:
        return self.scans.find_one({"employee_email": employee_email, "opportunity_id": opportunity_id}, _HIDE)

    def scan_set(self, employee_email: str, opportunity_id: str, fields: dict) -> None:
        self.scans.update_one({"employee_email": employee_email, "opportunity_id": opportunity_id},
                              {"$set": {**fields, "updated_at": _now()}}, upsert=True)

    def scan_claim(self, employee_email: str, opportunity_id: str, stale_before: datetime) -> bool:
        """Start a look only if none is running (one that has not moved since `stale_before` died)."""
        try:
            r = self.scans.update_one(
                {"employee_email": employee_email, "opportunity_id": opportunity_id,
                 "$or": [{"status": {"$ne": "looking"}}, {"updated_at": {"$lt": stale_before}}]},
                {"$set": {"status": "looking", "note": None, "started_at": _now(), "updated_at": _now()}},
                upsert=True)
            return bool(r.matched_count or r.upserted_id)
        except DuplicateKeyError:
            return False


_store: Optional[BidMailStore] = None
_lock = threading.Lock()


def get_bid_mail_store() -> BidMailStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = BidMailStore()
    return _store
