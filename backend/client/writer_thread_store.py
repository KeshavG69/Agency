"""The chat beside each document the Proposal Writer drafts.

One thread per (organization, opportunity, checklist item). Messages, oldest first:

    user      what the person typed (a question, or a change to make)
    step      one thing the writer did while working: "Searched your past performance for …"
    thinking  why it made a choice: "Led with the VA contract because L.4 asks for similar size"
    ai        what the writer said: the summary after a draft, or an answer to a question

The browser polls `after=<last id>`, so ids are Mongo ObjectIds (they sort by creation time) and
every message is its own document — appending never rewrites earlier ones.

Everything here is shown to the person, so nothing is ever a raw exception: callers log errors and
write a plain sentence.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Literal

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING

from client.mongo import mongo_db

Role = Literal["user", "step", "thinking", "ai"]
MAX_TEXT = 6000


class WriterThreadStore:
    def __init__(self):
        self.messages = mongo_db()["writer_threads"]

    def add(self, organization_id: str, opportunity_id: str, item_id: str, role: Role,
            text: str, *, by: str | None = None) -> dict:
        doc = {
            "organization_id": organization_id,
            "opportunity_id": opportunity_id,
            "item_id": item_id,
            "role": role,
            "text": (text or "").strip()[:MAX_TEXT],
            "by": by,
            "at": datetime.now(timezone.utc),
        }
        doc["_id"] = self.messages.insert_one(doc).inserted_id
        return _out(doc)

    def list(self, organization_id: str, opportunity_id: str, item_id: str,
             after: str | None = None, limit: int = 300) -> list[dict]:
        q: dict = {"organization_id": organization_id, "opportunity_id": opportunity_id,
                   "item_id": item_id}
        if after:
            try:
                q["_id"] = {"$gt": ObjectId(after)}
            except (InvalidId, TypeError):
                pass
        return [_out(d) for d in self.messages.find(q).sort("_id", ASCENDING).limit(limit)]

    def recent_conversation(self, organization_id: str, opportunity_id: str, item_id: str,
                            limit: int = 12) -> str:
        """The last few user / ai turns as plain text, for the answering agent's context."""
        rows = list(self.messages.find(
            {"organization_id": organization_id, "opportunity_id": opportunity_id,
             "item_id": item_id, "role": {"$in": ["user", "ai", "thinking"]}},
        ).sort("_id", -1).limit(limit))
        rows.reverse()
        who = {"user": "PERSON", "ai": "YOU", "thinking": "YOUR REASONING"}
        return "\n".join(f"{who[r['role']]}: {r['text']}" for r in rows)


def _out(doc: dict) -> dict:
    return {"id": str(doc["_id"]), "role": doc["role"], "text": doc["text"],
            "by": doc.get("by"), "at": doc["at"].isoformat() if doc.get("at") else None}


_store: WriterThreadStore | None = None
_lock = threading.Lock()


def get_writer_thread_store() -> WriterThreadStore:
    global _store
    with _lock:
        if _store is None:
            _store = WriterThreadStore()
        return _store
