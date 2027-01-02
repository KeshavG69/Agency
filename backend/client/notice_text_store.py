"""The whole text of a notice's documents, when it is longer than what the opportunity keeps.

An opportunity's `document_text` stops at DOC_DIGEST_STUFF_MAX_CHARS (a digest beyond it), sized
for the agents' context window. The first look (agent/first_pass.py) can read far more, so the
uncut text is kept here: in its own collection, because the opportunity document is passed whole
to every task and read by every list, and must stay small.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.settings import settings
from client.mongo import mongo_db

logger = logging.getLogger(__name__)

# More than the first look can read at ~4 characters a token, and far under Mongo's 16 MB.
_MAX_CHARS = settings.FIRST_PASS_MAX_TOKENS * 6


def _rows():
    return mongo_db(tz_aware=True)["notice_text"]


def keep_full_text(opportunity_id: str, organization_id: str, full: str, *, stored: str = "") -> None:
    """Keep `full` when it says more than the opportunity's own copy; otherwise drop any older
    row, so a notice whose documents shrank is not read from a stale one. Never raises."""
    try:
        key = {"opportunity_id": str(opportunity_id), "organization_id": str(organization_id)}
        if not full or len(full) <= len(stored or ""):
            _rows().delete_one(key)
            return
        _rows().update_one(key, {"$set": {"text": full[:_MAX_CHARS],
                                           "updated_at": datetime.now(timezone.utc)}}, upsert=True)
    except Exception as exc:  # noqa: BLE001 — the first look falls back to the opportunity's copy
        logger.warning("Could not keep the full notice text for %s: %s", opportunity_id, exc)


def full_text(opportunity_id: str, organization_id: str) -> str:
    """The whole text, or "" when the opportunity's own copy is all there is."""
    try:
        row = _rows().find_one({"opportunity_id": str(opportunity_id),
                                "organization_id": str(organization_id)}, {"text": 1})
        return (row or {}).get("text") or ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not read the full notice text for %s: %s", opportunity_id, exc)
        return ""
