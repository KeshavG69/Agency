"""proposal_requirements — one reviewed checklist per opportunity.

The agent's outline is a DRAFT. A person corrects it, ticks items off and attaches files, then
approves it, so the row holds human work as well as machine output. That is why a re-read
(an amendment arrived) MERGES instead of replacing: ticks, notes and files survive on any item
that is still required, and items a person added by hand are never removed.

Status: reading -> ready -> approved; or failed. A re-read of an approved list returns it to
`ready`, because the requirements may have changed and need looking at again.

A small summary (`requirements_status/done/total/approved_at`) is mirrored onto the opportunity
so the pipeline and the task planner can read it without a second query.
"""
from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

from bson import ObjectId
from pymongo import ReturnDocument

from client.mongo import mongo_db
from models.requirements import ProposalOutline

logger = logging.getLogger(__name__)

READING, READY, APPROVED, FAILED = "reading", "ready", "approved", "failed"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _new_item(**fields) -> dict:
    return {"id": uuid.uuid4().hex[:12], "done": False, "note": "", "files": [], "gaps": [],
            "gen_status": None, "added_by_person": False, **fields}


def replaced_by_package(item: dict) -> bool:
    """A line the solicitation read listed for Collecct to write, that nobody has touched, and
    that the package's own lines did not take over: the package wrote it as separate sections
    (a "White Paper" line beside its Title Page, Executive Summary...). It is set aside, never
    deleted: it leaves the counts and is listed apart, so nothing disappears silently."""
    return (not item.get("added_by_person") and not item.get("added_by_package")
            and item.get("production", "write") == "write"
            and not item.get("files") and not item.get("gen_status")
            and not item.get("done") and not (item.get("note") or "").strip())


_COMMON = set("a an and the of for to in on or with if not part parts volume section attachment "
              "appendix exhibit tab factor signed completed i ii iii iv v vi vii viii".split())


def covered(item: dict, wanted: list[dict]) -> bool:
    """Whether a document Collecct writes holds what this line asks for: most of the words of its
    title are in one written document's title, contents or round. A line nothing covers stays on
    the list, so it reads "not written yet" instead of disappearing (2027-01-01: a price volume's
    past performance was set aside as written when no writer had been given it)."""
    import re

    words = lambda s: set(re.findall(r"[a-z0-9]+", (s or "").lower()))  # noqa: E731
    title = {w for w in words(item.get("title")) - _COMMON if not w.isdigit()}
    if not title:
        return True
    return any(len(title & words(f"{w.get('title')} {w.get('detail')} {w.get('phase')}")) >= 0.6 * len(title)
               for w in wanted if w.get("production", "write") == "write")


def counted(items: list[dict]) -> list[dict]:
    """The lines that still count: everything but those the package replaced."""
    return [i for i in items if not i.get("replaced_by_package")]


class RequirementsStore:
    def __init__(self) -> None:
        self.db = mongo_db(tz_aware=True)
        self.rows = self.db["proposal_requirements"]
        self.opps = self.db["opportunities"]

    def _mirror(self, row: dict) -> None:
        # Only what is due with this offer counts: drafts prepared for later rounds don't.
        items = [i for i in counted(row.get("items") or []) if i.get("due_now", True)]
        self.opps.update_one(
            {"_id": ObjectId(row["opportunity_id"]), "organization_id": row["organization_id"]},
            {"$set": {
                "requirements_status": row.get("status"),
                "requirements_done": sum(1 for i in items if i.get("done")),
                "requirements_total": len(items),
                "requirements_approved_at": row.get("approved_at"),
            }},
        )

    def get(self, organization_id: str, opportunity_id: str) -> Optional[dict]:
        return self.rows.find_one(
            {"organization_id": organization_id, "opportunity_id": opportunity_id},
            {"_id": 0, "source_text": 0})

    def source_text(self, organization_id: str, opportunity_id: str) -> str:
        """The package as it was read, so each writer doesn't re-download and re-parse it."""
        row = self.rows.find_one({"organization_id": organization_id, "opportunity_id": opportunity_id},
                                 {"source_text": 1})
        return (row or {}).get("source_text") or ""

    def _update(self, organization_id: str, opportunity_id: str, update: dict) -> Optional[dict]:
        row = self.rows.find_one_and_update(
            {"organization_id": organization_id, "opportunity_id": opportunity_id}, update,
            projection={"_id": 0, "source_text": 0}, return_document=ReturnDocument.AFTER,
        )
        if row:
            self._mirror(row)
        return row

    def mark_reading(self, organization_id: str, opportunity_id: str) -> None:
        now = _utc_now()
        row = self.rows.find_one_and_update(
            {"organization_id": organization_id, "opportunity_id": opportunity_id},
            {"$set": {"status": READING, "error": None, "updated_at": now},
             "$setOnInsert": {"items": [], "created_at": now}},
            upsert=True, projection={"_id": 0, "source_text": 0}, return_document=ReturnDocument.AFTER,
        )
        self._mirror(row)

    def mark_failed(self, organization_id: str, opportunity_id: str, error: str) -> None:
        self._update(organization_id, opportunity_id,
                     {"$set": {"status": FAILED, "error": error[:300], "updated_at": _utc_now()}})

    def save_outline(self, organization_id: str, opportunity_id: str, outline: ProposalOutline,
                     files: dict, source_text: str = "") -> Optional[dict]:
        """Store a fresh reading, carrying a person's work across to the items that remain."""
        from utils.requirement_match import pair

        old = self.get(organization_id, opportunity_id) or {}
        old_items = old.get("items") or []
        # Exact titles first, then Jev for the ones worded differently this time.
        pairs = pair([it.model_dump() for it in outline.items], old_items)
        taken = {id(o) for o in pairs.values()}
        items = []
        for n, it in enumerate(outline.items):
            prev = pairs.get(n) or {}
            item = _new_item(**it.model_dump())
            for keep in ("id", "done", "note", "files", "gaps", "gen_status"):
                if keep in prev:
                    item[keep] = prev[keep]
            items.append(item)
        # What a person added stays. What they ticked or attached but the new reading no longer
        # lists stays too, flagged, so it can't vanish without anyone noticing.
        for leftover in (o for o in old_items if id(o) not in taken):
            if leftover.get("added_by_person") or leftover.get("added_by_package"):
                items.append(leftover)  # a later round's document isn't in a reading of what is due now
            elif leftover.get("done") or leftover.get("files"):
                items.append({**leftover, "dropped_by_reread": True})
        body = outline.model_dump(exclude={"items"})
        return self._update(organization_id, opportunity_id, {"$set": {
            **body, "items": items, "files": files, "source_text": source_text,
            "status": READY, "error": None,
            "read_at": _utc_now(), "approved_at": None, "approved_by": None, "updated_at": _utc_now(),
        }})

    def edit_items(self, organization_id: str, opportunity_id: str, item_ids: list[str],
                   fields: dict) -> Optional[dict]:
        """edit_item for several lines at once, with the same fields: one update and one mirror,
        where a loop of edit_item is two round trips per line (and sends the whole checklist
        back each time)."""
        ids = [i for i in dict.fromkeys(item_ids) if i]
        if not ids:
            return self.get(organization_id, opportunity_id)
        sets = {f"items.$[line].{k}": v for k, v in fields.items()}
        sets["updated_at"] = _utc_now()
        row = self.rows.find_one_and_update(
            {"organization_id": organization_id, "opportunity_id": opportunity_id},
            {"$set": sets}, array_filters=[{"line.id": {"$in": ids}}],
            projection={"_id": 0, "source_text": 0}, return_document=ReturnDocument.AFTER,
        )
        if row:
            self._mirror(row)
        return row

    def edit_item(self, organization_id: str, opportunity_id: str, item_id: str, fields: dict) -> Optional[dict]:
        sets = {f"items.$.{k}": v for k, v in fields.items()}
        sets["updated_at"] = _utc_now()
        row = self.rows.find_one_and_update(
            {"organization_id": organization_id, "opportunity_id": opportunity_id, "items.id": item_id},
            {"$set": sets}, projection={"_id": 0, "source_text": 0}, return_document=ReturnDocument.AFTER,
        )
        if row:
            self._mirror(row)
        return row

    # A write in flight stamps `gen_at` at each stage (queued, writing, drafted, reworded). One that
    # stops stamping died with its worker (a deploy or restart kills the task mid-run, and nothing
    # else ever moves the line on), so the line would sit on "Writing…" with its button disabled
    # forever. The slowest single stage is the writer: three tries of up to 10 minutes. Queued work
    # can legitimately wait behind a big package.
    _STUCK_MINUTES = {"writing": 35, "queued": 60}

    def expire_stuck(self, organization_id: str, opportunity_id: str, row: Optional[dict]) -> Optional[dict]:
        """Mark writes that stopped making progress as failed, so they can be started again."""
        now = _utc_now()
        for item in (row or {}).get("items") or []:
            limit = self._STUCK_MINUTES.get(item.get("gen_status") or "")
            since = item.get("gen_at") or (row or {}).get("updated_at")
            if not limit or not since:
                continue
            if since.tzinfo is None:
                since = since.replace(tzinfo=timezone.utc)
            if (now - since).total_seconds() > limit * 60:
                logger.warning("Write of %s/%s stuck on %s since %s: marking it failed",
                               opportunity_id, item.get("id"), item.get("gen_status"), since)
                row = self.edit_item(organization_id, opportunity_id, item["id"], {
                    "gen_status": "failed",
                    "gen_error": "The write was interrupted (the server restarted). Write it again.",
                }) or row
        return row

    def add_writer_note(self, organization_id: str, opportunity_id: str, item_id: str, text: str,
                        by: str) -> Optional[dict]:
        """What a person told the writer for this document. Notes add up: an answer given for one
        rewrite still holds for the next."""
        return self.rows.find_one_and_update(
            {"organization_id": organization_id, "opportunity_id": opportunity_id, "items.id": item_id},
            {"$push": {"items.$.writer_notes": {"text": text, "by": by, "at": _utc_now()}},
             "$set": {"updated_at": _utc_now()}},
            projection={"_id": 0, "source_text": 0}, return_document=ReturnDocument.AFTER,
        )

    def add_item(self, organization_id: str, opportunity_id: str, title: str, kind: str, detail: str) -> Optional[dict]:
        item = _new_item(title=title, kind=kind, detail=detail, page_limit=None, format=None,
                         source_ref=None, quote="", verified=True, added_by_person=True)
        return self._update(organization_id, opportunity_id,
                            {"$push": {"items": item}, "$set": {"updated_at": _utc_now()}})

    def sync_package(self, organization_id: str, opportunity_id: str, wanted: list[dict],
                     also: list[dict] | None = None) -> Optional[dict]:
        """Make the checklist hold every document of every round. `wanted` are the package's items
        (title, kind, production, detail, page_limit, format, source_ref, phase, phase_order,
        due_now, output, needs_restricted). An item already on the list keeps its id, files and
        ticks and gains its round; a new one is added, marked as the package's."""
        from utils.requirement_match import pair

        row = self.get(organization_id, opportunity_id) or {}
        old = [i for i in row.get("items") or [] if not i.get("dropped_by_reread")]
        rest = [i for i in row.get("items") or [] if i.get("dropped_by_reread")]
        # `also`: lines the company prices or attaches itself. Listed after the documents Collecct
        # writes (callers rely on those coming first, in order), and paired the same way.
        wanted = [*wanted, *(also or [])]
        pairs = pair(wanted, old)
        # A line that holds a price keeps being a price line: turned into a written document, its
        # price files would be shown to people who may not see pricing.
        pairs = {n: o for n, o in pairs.items()
                 if not (o.get("pricing") and wanted[n].get("production", "write") != "price")}
        taken = {id(o) for o in pairs.values()}
        items = []
        for n, w in enumerate(wanted):
            prev = pairs.get(n)
            if prev is not None:
                # The row keeps its id, files and ticks, but WHAT the document is comes from the
                # package: its title, contents and limits. Kept as the first reading worded them,
                # a row named for a whole volume ("Volume I", past performance AND management
                # approach) was paired with one part of it, so the writer wrote the whole volume
                # there and the management approach a second time on its own row (2026-12-24).
                said = {k: w[k] for k in ("title", "kind", "production", "detail", "page_limit",
                                          "format", "source_ref") if w.get(k)}
                items.append({**prev, **said, "replaced_by_package": False,
                              **{k: w.get(k) for k in ("phase", "phase_order", "due_now", "output",
                                                       "needs_restricted")}})
            else:
                items.append(_new_item(**{"page_limit": None, "format": None, "source_ref": None, "quote": "",
                                          "verified": True, **w}, added_by_package=True))
        items += [{**o, "replaced_by_package": covered(o, wanted)} if replaced_by_package(o) else o
                  for o in old if id(o) not in taken] + rest
        return self._update(organization_id, opportunity_id,
                            {"$set": {"items": items, "updated_at": _utc_now()}})

    def remove_item(self, organization_id: str, opportunity_id: str, item_id: str) -> Optional[dict]:
        return self._update(organization_id, opportunity_id,
                            {"$pull": {"items": {"id": item_id}}, "$set": {"updated_at": _utc_now()}})

    def set_email(self, organization_id: str, opportunity_id: str, email: dict) -> Optional[dict]:
        return self._update(organization_id, opportunity_id,
                            {"$set": {"email": email, "updated_at": _utc_now()}})

    def approve(self, organization_id: str, opportunity_id: str, by_email: str) -> Optional[dict]:
        return self._update(organization_id, opportunity_id, {"$set": {
            "status": APPROVED, "approved_at": _utc_now(), "approved_by": by_email, "updated_at": _utc_now(),
        }})


_store: Optional[RequirementsStore] = None
_lock = threading.RLock()


def get_requirements_store() -> RequirementsStore:
    global _store
    with _lock:
        if _store is None:
            _store = RequirementsStore()
        return _store
