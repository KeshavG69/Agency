"""Contracts — the work after a win.

One document per contract in `contracts`, with its deliverables (and each deliverable's
submissions) embedded. A contract has at most a few dozen deliverables and a few hundred
submissions over its life, so embedding keeps every screen a single read and every status
change a single atomic write.

    Deliverable = what the contract requires: title, CDRL number, who receives it, how often.
    Submission  = ONE delivery of it: a period, a due date, a status, the files sent.

Visibility follows the opportunity rule (see CRMStore._visibility_query): a contract carries the
`assigned_to` of the bid it was won from, and an admin sees everything. A contract added by
hand starts unassigned, i.e. visible to the whole org.

Dates are calendar dates stored as "YYYY-MM-DD" strings in UTC terms (the product's day
boundary — see crm_store._utc_today), never datetimes: a due date has no time of day, and a
datetime is how a due date silently moves by one in a timezone east of Greenwich.
"""
from __future__ import annotations

import calendar
import threading
from datetime import date, datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from client.mongo import mongo_db

SUBMISSION_STATUSES = (
    "not_started", "in_progress", "submitted", "under_review", "accepted", "rejected", "canceled",
)
FREQUENCIES = ("monthly", "quarterly", "once", "as_required")
ROLES = ("prime", "sub")

# Fields a person may edit on the contract itself (PATCH). Deliverables have their own routes.
EDITABLE = ("title", "number", "agency", "role", "contract_type", "naics", "value", "pop", "contacts")

# How many future submissions a recurring deliverable is created with. Rolling them forward as
# dates pass is the scheduler's job (phase 4); until then a new deliverable shows its next few.
UPCOMING = 3

DEFAULT_CONTACTS = [
    {"role": "Program manager", "side": "ours", "name": None},
    {"role": "Contract manager", "side": "ours", "name": None},
    {"role": "Contracting officer", "side": "government", "name": None},
    {"role": "COR", "side": "government", "name": None},
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _oid(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _serialize(doc: dict | None) -> dict | None:
    if doc and "_id" in doc:
        doc["id"] = str(doc.pop("_id"))
    return doc


def _add_months(d: date, months: int, day: int) -> date:
    """`day` of the month `months` after d's month, clamped to that month's length."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def upcoming_submissions(frequency: str, due_day: int | None, today: date | None = None,
                         count: int = UPCOMING) -> list[dict]:
    """The next `count` submissions of a recurring deliverable, due on or after today.

    The report FOR a period is due in the period after it (October's monthly report is due on
    the 10th of November). `period_key` ("2026-10") identifies the period, so a later
    roll-forward can tell which periods already exist and never creates one twice.
    """
    if frequency not in ("monthly", "quarterly"):
        return []
    today = today or _today()
    step = 3 if frequency == "quarterly" else 1
    day = due_day or 10
    out: list[dict] = []
    period = date(today.year, today.month, 1)
    # Start a step back so a period whose report is still due this month is included.
    period = _add_months(period, -step, 1)
    for _ in range(24):
        due = _add_months(period, step, day)
        if due >= today:
            out.append({
                "id": str(ObjectId()),
                "period_key": period.strftime("%Y-%m"),
                "period": period.strftime("%b %Y"),
                "due": due.isoformat(),
                "status": "not_started",
                "submitted_at": None,
                "files": [],
                "ai_draft": False,
            })
            if len(out) >= count:
                break
        period = _add_months(period, step, 1)
    return out


class ContractStore:
    def __init__(self):
        self.contracts = mongo_db()["contracts"]

    # ---- visibility ------------------------------------------------------------------
    @staticmethod
    def _scope(organization_id: str, viewer_id: str | None, is_admin: bool) -> dict:
        q: dict = {"organization_id": organization_id}
        if not is_admin and viewer_id:
            q["$or"] = [
                {"assigned_to": viewer_id},
                {"assigned_to": {"$in": [None, []]}},
                {"assigned_to": {"$exists": False}},
            ]
        return q

    # ---- reads -----------------------------------------------------------------------
    def list(self, organization_id: str, viewer_id: str | None, is_admin: bool,
             opportunity_id: str | None = None) -> list[dict]:
        q = self._scope(organization_id, viewer_id, is_admin)
        if opportunity_id:
            q["opportunity_id"] = opportunity_id
        docs = self.contracts.find(q).sort(
            "updated_at", DESCENDING
        ).limit(500)
        return [_serialize(d) for d in docs]

    def get(self, contract_id: str, organization_id: str, viewer_id: str | None,
            is_admin: bool) -> dict | None:
        oid = _oid(contract_id)
        if oid is None:
            return None
        q = self._scope(organization_id, viewer_id, is_admin)
        q["_id"] = oid
        return _serialize(self.contracts.find_one(q))

    def get_by_opportunity(self, organization_id: str, opportunity_id: str) -> dict | None:
        return _serialize(self.contracts.find_one(
            {"organization_id": organization_id, "opportunity_id": opportunity_id}
        ))

    # ---- creation --------------------------------------------------------------------
    def create(self, organization_id: str, fields: dict, created_by: str | None) -> dict:
        """A contract added by hand (an award won outside the pipeline, or one already held)."""
        now = _now()
        doc = {
            "organization_id": organization_id,
            "opportunity_id": None,
            "created_from": "manual",
            "created_by": created_by,
            "assigned_to": [],
            "deliverables": [],
            "sharepoint_folder": None,
            "contacts": [dict(c) for c in DEFAULT_CONTACTS],
            "created_at": now,
            "updated_at": now,
            **{k: fields.get(k) for k in EDITABLE if k in fields},
        }
        doc.setdefault("contacts", [dict(c) for c in DEFAULT_CONTACTS])
        res = self.contracts.insert_one(doc)
        doc["_id"] = res.inserted_id
        return _serialize(doc)

    def create_from_opportunity(self, opp: dict, created_by: str | None) -> tuple[dict, bool]:
        """The contract for a won bid — created once, however many times Won is clicked.

        Copies only what the bid actually knows (title, agency, NAICS, value, who's on it, its
        folder). The award's own facts — contract number, period of performance, obligated and
        ceiling values — are NOT on a solicitation, so they start empty for the user (or, later,
        the agent reading the award) to fill in. Returns (contract, created_now).
        """
        org = str(opp["organization_id"])
        opp_id = str(opp.get("id") or opp.get("_id"))
        now = _now()
        value = opp.get("estimated_value")
        insert = {
            "organization_id": org,
            "opportunity_id": opp_id,
            "created_from": "won",
            "created_by": created_by,
            "title": opp.get("title") or "Untitled contract",
            "number": None,
            "agency": opp.get("agency"),
            "role": None,
            "contract_type": None,
            "naics": opp.get("naics"),
            "value": {"current": value} if isinstance(value, (int, float)) and value > 0 else {},
            "pop": {},
            "contacts": [dict(c) for c in DEFAULT_CONTACTS],
            "assigned_to": list(opp.get("assigned_to") or []),
            "sharepoint_folder": opp.get("sharepoint_folder"),
            "deliverables": [],
            "created_at": now,
        }
        try:
            doc = self.contracts.find_one_and_update(
                {"organization_id": org, "opportunity_id": opp_id},
                {"$setOnInsert": insert, "$set": {"updated_at": now}},
                upsert=True,
                return_document=ReturnDocument.BEFORE,
            )
        except DuplicateKeyError:
            # Two Won clicks racing: the other one created it.
            doc = {"_already": True}
        created = doc is None
        return self.get_by_opportunity(org, opp_id), created

    def roll_forward_org(self, organization_id: str, today: date | None = None) -> int:
        """Keep every recurring deliverable's next UPCOMING periods on the books.

        Idempotent by `period_key`: a period that already exists — whatever its status, even
        one somebody already started or skipped — is never touched or re-created; only missing
        ones are appended. Periods that start after the contract's end date are not created.
        Returns how many submissions were added.
        """
        from pymongo import UpdateOne

        today = today or _today()
        added = 0
        ops: list = []
        for c in self.contracts.find(
            {"organization_id": organization_id,
             "deliverables.frequency": {"$in": ["monthly", "quarterly"]}},
            {"deliverables": 1, "pop": 1},
        ):
            end = (c.get("pop") or {}).get("end")
            pushes: dict = {}
            filters: list[dict] = []
            for i, d in enumerate(c.get("deliverables") or []):
                if d.get("frequency") not in ("monthly", "quarterly"):
                    continue
                have = {s.get("period_key") for s in d.get("submissions") or []}
                new = [
                    s for s in upcoming_submissions(d["frequency"], d.get("due_day"), today)
                    if s["period_key"] not in have and (not end or f"{s['period_key']}-01" <= end)
                ]
                if new:
                    ident = f"d{i}"
                    pushes[f"deliverables.$[{ident}].submissions"] = {"$each": new}
                    filters.append({f"{ident}.id": d["id"]})
                    added += len(new)
            if pushes:
                ops.append(UpdateOne({"_id": c["_id"]}, {"$push": pushes}, array_filters=filters))
        if ops:  # one bulk write for the organisation, not one update per contract
            self.contracts.bulk_write(ops, ordered=False)
        return added

    # ---- AI reading (suggested deliverables) --------------------------------------------
    # `reading` on the contract: {status: reading|ready|failed, message, summary, read_at,
    # from_summary, items: [{id, title, cdrl, recipient, frequency, due_day, due_rule, quote,
    # verified, state: pending|accepted|dismissed}]}. Suggestions never touch `deliverables`
    # until a person accepts one.

    def set_reading(self, contract_id: str, organization_id: str, status: str,
                    message: str | None = None) -> None:
        oid = _oid(contract_id)
        if oid is None:
            return
        sets = {"reading.status": status, "reading.message": message, "updated_at": _now()}
        self.contracts.update_one({"_id": oid, "organization_id": organization_id}, {"$set": sets})

    def save_suggestions(self, contract_id: str, organization_id: str, items: list[dict],
                         summary: str, from_summary: bool) -> None:
        oid = _oid(contract_id)
        if oid is None:
            return
        # Don't re-suggest what's already on the contract (same CDRL, or same title).
        current = self.contracts.find_one({"_id": oid}, {"deliverables": 1}) or {}
        have = {(d.get("cdrl") or "").upper() for d in current.get("deliverables") or [] if d.get("cdrl")}
        have_titles = {(d.get("title") or "").strip().lower() for d in current.get("deliverables") or []}
        fresh = [
            {**it, "id": str(ObjectId()), "state": "pending"}
            for it in items
            if not ((it.get("cdrl") or "").upper() in have and it.get("cdrl"))
            and (it.get("title") or "").strip().lower() not in have_titles
        ]
        self.contracts.update_one(
            {"_id": oid, "organization_id": organization_id},
            {"$set": {"reading": {
                "status": "ready", "message": None, "summary": summary, "read_at": _now(),
                "from_summary": from_summary, "items": fresh,
            }, "updated_at": _now()}},
        )

    def resolve_suggestion(self, contract_id: str, organization_id: str, suggestion_id: str,
                           accept: bool) -> dict | None:
        """Accept (adds it as a real deliverable) or dismiss one suggestion. Returns the contract."""
        oid = _oid(contract_id)
        if oid is None:
            return None
        doc = self.contracts.find_one({"_id": oid, "organization_id": organization_id}, {"reading": 1})
        item = next((i for i in ((doc or {}).get("reading") or {}).get("items") or []
                     if i.get("id") == suggestion_id and i.get("state") == "pending"), None)
        if item is None:
            return None
        self.contracts.update_one(
            {"_id": oid, "reading.items.id": suggestion_id},
            {"$set": {"reading.items.$.state": "accepted" if accept else "dismissed"}},
        )
        if accept:
            return self.add_deliverable(contract_id, organization_id, {
                "title": item["title"], "cdrl": item.get("cdrl"),
                "recipient": item.get("recipient") or "COR",
                "frequency": item["frequency"], "due_day": item.get("due_day")
                if item["frequency"] in ("monthly", "quarterly") else None,
            } | ({"due_day": 10} if item["frequency"] in ("monthly", "quarterly")
                 and not item.get("due_day") else {}))
        return _serialize(self.contracts.find_one({"_id": oid}))

    def backfill_folder(self, contract_id: str, folder: dict) -> None:
        """Set the folder on a contract that was created before its bid's folder existed."""
        oid = _oid(contract_id)
        if oid is not None:
            self.contracts.update_one(
                {"_id": oid, "sharepoint_folder": None}, {"$set": {"sharepoint_folder": folder}}
            )

    # ---- edits -----------------------------------------------------------------------
    def update(self, contract_id: str, organization_id: str, fields: dict) -> dict | None:
        oid = _oid(contract_id)
        if oid is None:
            return None
        patch = {k: v for k, v in fields.items() if k in EDITABLE}
        patch["updated_at"] = _now()
        return _serialize(self.contracts.find_one_and_update(
            {"_id": oid, "organization_id": organization_id},
            {"$set": patch},
            return_document=ReturnDocument.AFTER,
        ))

    def add_deliverable(self, contract_id: str, organization_id: str, d: dict) -> dict | None:
        oid = _oid(contract_id)
        if oid is None:
            return None
        deliverable = {
            "id": str(ObjectId()),
            "title": d["title"],
            "cdrl": d.get("cdrl") or None,
            "recipient": d.get("recipient") or "COR",
            "frequency": d["frequency"],
            "due_day": d.get("due_day") if d["frequency"] in ("monthly", "quarterly") else None,
            "created_at": _now(),
            "submissions": upcoming_submissions(d["frequency"], d.get("due_day")),
        }
        if d["frequency"] == "once" and d.get("due"):
            deliverable["submissions"] = [{
                "id": str(ObjectId()), "period_key": "once", "period": "One-time",
                "due": d["due"], "status": "not_started", "submitted_at": None, "files": [],
                "ai_draft": False,
            }]
        return _serialize(self.contracts.find_one_and_update(
            {"_id": oid, "organization_id": organization_id},
            {"$push": {"deliverables": deliverable}, "$set": {"updated_at": _now()}},
            return_document=ReturnDocument.AFTER,
        ))

    def delete_deliverable(self, contract_id: str, organization_id: str,
                           deliverable_id: str) -> dict | None:
        oid = _oid(contract_id)
        if oid is None:
            return None
        return _serialize(self.contracts.find_one_and_update(
            {"_id": oid, "organization_id": organization_id},
            {"$pull": {"deliverables": {"id": deliverable_id}}, "$set": {"updated_at": _now()}},
            return_document=ReturnDocument.AFTER,
        ))

    def set_submission_status(self, contract_id: str, organization_id: str, deliverable_id: str,
                              submission_id: str, status: str) -> dict | None:
        """Move one submission to `status`. Marking it submitted stamps the date (once)."""
        oid = _oid(contract_id)
        if oid is None:
            return None
        sets: dict = {
            "deliverables.$[d].submissions.$[s].status": status,
            "updated_at": _now(),
        }
        if status != "in_progress":
            # A draft is only "ready" while the submission is being worked on.
            sets["deliverables.$[d].submissions.$[s].ai_draft"] = False
        doc = self.contracts.find_one_and_update(
            {"_id": oid, "organization_id": organization_id,
             "deliverables": {"$elemMatch": {"id": deliverable_id, "submissions.id": submission_id}}},
            {"$set": sets},
            array_filters=[{"d.id": deliverable_id}, {"s.id": submission_id}],
            return_document=ReturnDocument.AFTER,
        )
        if doc and status == "submitted":
            self.contracts.update_one(
                {"_id": oid},
                {"$set": {"deliverables.$[d].submissions.$[s].submitted_at": _today().isoformat()}},
                array_filters=[{"d.id": deliverable_id},
                               {"s.id": submission_id, "s.submitted_at": None}],
            )
            doc = self.contracts.find_one({"_id": oid})
        return _serialize(doc)


_store: ContractStore | None = None
_lock = threading.Lock()


def get_contract_store() -> ContractStore:
    global _store
    with _lock:
        if _store is None:
            _store = ContractStore()
        return _store
