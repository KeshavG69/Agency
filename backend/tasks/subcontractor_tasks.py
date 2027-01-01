"""Researching a bid's subcontractor, so the documents can say true things about it.

Three sources, each named on everything it gives:
  SAM.gov       the company's registration: legal name, UEI, CAGE, set-aside types, NAICS (free)
  USAspending   the prime contracts the government has awarded it (free)
  its own files what a person uploaded for it, read by a cheap model and checked by code

A company is only looked up once a person has said which registration is theirs (a UEI): two
companies can share a name. Until then the matches found by name are kept for them to pick from.
"""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime, timezone

from app.worker import celery_app
from client.subcontractor_store import get_subcontractor_store

logger = logging.getLogger(__name__)

_TEXT_CAP = 80_000
_AWARDS = 8
UNREADABLE = "Couldn't read any text in this file. It may be a scan or a picture."


def _read(organization_id: str, doc: dict) -> tuple[str | None, str | None]:
    """(text, note) of one uploaded file, fetched from the company's storage."""
    from utils import file_store
    from utils.doc_parse import parse_document

    data = file_store.download(organization_id, doc["drive_id"], doc["item_id"])
    ext = os.path.splitext(doc.get("name") or "")[1] or ".bin"
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(data)
        path = tmp.name
    try:
        text = parse_document(path, max_chars=_TEXT_CAP, filename=doc.get("name"))
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    text = (text or "").strip()
    return (text, None) if text else (None, UNREADABLE)


def look_up(sub: dict) -> dict:
    """The SAM.gov and USAspending part, as the fields to save. Never raises."""
    from utils import sam_gov, usaspending

    out: dict = {}
    uei = (sub.get("uei") or "").strip().upper()
    if not uei:
        try:
            found = sam_gov.search_entities(sub.get("name") or "")
        except Exception:  # noqa: BLE001
            logger.warning("Subcontractor %s: SAM.gov name search failed", sub.get("id"))
            return {"sam_note": "Couldn't reach SAM.gov just now. Try again later."}
        return {"sam_matches": found, "sam": None, "awards": [],
                "sam_note": None if found else "No active SAM.gov registration found under this name. "
                                                "If you know their UEI, add it."}
    try:
        entity = sam_gov.entity_cached(uei)
    except Exception:  # noqa: BLE001
        logger.warning("Subcontractor %s: SAM.gov lookup failed", sub.get("id"))
        return {"sam_note": "Couldn't reach SAM.gov just now. Try again later."}
    if not entity:
        return {"sam": None, "awards": [], "sam_matches": [],
                "sam_note": "SAM.gov has no registration under that UEI. Check it and try again."}
    out.update({"sam": {k: entity.get(k) for k in ("legal_business_name", "uei", "cage_code", "registration_status",
                                                   "registration_expiration", "business_types", "naics",
                                                   "physical_address")},
                "sam_matches": [], "sam_note": None})
    try:
        rows = usaspending.past_awards(uei, max_pages=1)[:_AWARDS]
        out["awards"] = [{k: r.get(k) for k in ("award_id", "agency", "sub_agency", "obligated", "start_date",
                                                "end_date", "description", "url")} for r in rows]
    except Exception:  # noqa: BLE001
        logger.warning("Subcontractor %s: USAspending lookup failed", sub.get("id"))
        out["awards_note"] = "Couldn't reach USAspending just now."
    return out


@celery_app.task(bind=True, name="subcontractors.research", max_retries=0)
def research_subcontractor_task(self, organization_id: str, opportunity_id: str, sub_id: str) -> dict:
    from agent.subcontractor_profile import build_profile
    from utils.ai_errors import credit_sentence

    store = get_subcontractor_store()
    sub = store.get(organization_id, opportunity_id, sub_id)
    if not sub:
        return {"sub_id": sub_id, "status": "gone"}
    fields: dict = {}
    try:
        fields.update(look_up(sub))
        for doc in store.list_docs(organization_id, opportunity_id, sub_id, with_text=True):
            if doc.get("text") or doc.get("read_note"):
                continue
            try:
                text, note = _read(organization_id, doc)
            except Exception:  # noqa: BLE001
                logger.exception("Subcontractor %s: couldn't read %s", sub_id, doc.get("name"))
                text, note = None, "Couldn't fetch this file from your storage to read it."
            store.set_doc_text(organization_id, sub_id, doc["item_id"], text, note)
        docs = store.list_docs(organization_id, opportunity_id, sub_id, with_text=True)
        readable = [d for d in docs if d.get("text")]
        if readable:
            profile, dropped = build_profile(sub["name"], readable)
            fields.update({"profile": profile.model_dump(), "profile_dropped": dropped,
                           "profile_from": sorted(d["name"] for d in readable)})
        else:
            fields.update({"profile": None, "profile_dropped": 0, "profile_from": []})
        fields.update({"research": "done", "research_note": None})
    except Exception as exc:  # noqa: BLE001
        logger.exception("Subcontractor %s: research failed", sub_id)
        fields.update({"research": "failed",
                       "research_note": credit_sentence(exc) or "Couldn't finish researching this company. Try again in a few minutes."})
    fields["researched_at"] = datetime.now(timezone.utc)
    store.edit(organization_id, opportunity_id, sub_id, fields)
    # A file uploaded while this run was going was not in the list it read. Read it now, in a
    # run of its own, instead of leaving it "not read yet" until someone presses a button.
    if fields["research"] == "done" and any(
            not d.get("chars") and not d.get("read_note")
            for d in store.list_docs(organization_id, opportunity_id, sub_id)):
        from routers.subcontractors import start_research

        start_research(organization_id, opportunity_id, sub_id)
    if fields["research"] == "done":  # what is now known about them may close a gap on the matrix
        from tasks.capability_tasks import mark_partners_task

        mark_partners_task.delay(opportunity_id, organization_id)
    return {"sub_id": sub_id, "status": fields["research"]}
