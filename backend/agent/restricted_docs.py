"""Solicitation documents a bid can't get from SAM.gov: CUI, classified, export-controlled or
"available on request". Many DoD notices post only the public attachments and say in the
description that the solicitation itself must be requested by email (often only from cleared
contractors with JCP certification). Without those files the requirements and the writer see a
fraction of the bid, so we find them and draft the request.

The model only READS the notice; everything it returns is checked against the notice text, and
the email itself is built from a template filled with the company's own registered details.
Nothing is sent: the draft goes to a person, who sends it from their own mailbox.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Optional

from agno.agent import Agent
from pydantic import BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)


# Cheap gate before any model call: a description without one of these words is never restricted.
_HINT = re.compile(
    r"\b(CUI|controlled unclassified|restricted|upon request|on request|by request|"
    r"bidders'?|proposers'?|reading room|library|JCP|joint certification|DD[- ]?254|classified|"
    r"export[- ]controlled|ITAR|EAR99|request (the|these|access|a copy))\b", re.I)


class RestrictedReading(BaseModel):
    restricted: bool = Field(description="True only if the notice says some solicitation documents are NOT posted publicly")
    documents: list[str] = Field(default_factory=list, description="Each withheld document, named exactly as the notice names it")
    request_to: Optional[str] = Field(None, description="The email address the notice says to send the request to, copied exactly")
    subject: Optional[str] = Field(None, description="The subject line the notice prescribes, copied exactly; null if none")
    fields: list[str] = Field(default_factory=list, description="What the request must include, in the notice's order, as short labels")
    who_may_request: Optional[str] = Field(None, description="Who is eligible (e.g. US citizens at cleared contractors with active JCP), in plain words; null if not stated")
    quote: str = Field("", description="5-40 words copied exactly from the notice that say the documents are withheld or by request")


_INSTRUCTIONS = """You read one U.S. government contract notice. Decide whether some of the
solicitation documents are withheld from the public posting: marked CUI, classified, export-
controlled, kept in a bidders' or proposers' library, or available only on request.

Rules:
- Only what the notice says. A notice that merely mentions security clearances for the WORK, with
  every document posted, is NOT restricted.
- documents: the withheld ones only, named exactly as the notice names them. Leave out documents
  that are among the PUBLIC FILES list.
- request_to, subject, quote: copied character for character from the notice.
- fields: what the notice asks the requester to include (company name, CAGE code, ...).
Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _agent() -> Agent:
    import json

    return Agent(
        name="Restricted documents",
        model=get_chat_llm_agno(model=settings.ANALYST_MODEL, max_tokens=4000, reasoning_effort="low"),
        instructions=_INSTRUCTIONS.format(schema=json.dumps(RestrictedReading.model_json_schema())),
    )


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9@.]+", " ", (s or "").lower()).strip()


def read_notice(title: str, description: str, public_files: list[str]) -> RestrictedReading | None:
    """What the notice withholds, proven against its own words. None when nothing is withheld."""
    if not description or not _HINT.search(description):
        return None
    message = (f"NOTICE: {title}\n\nPUBLIC FILES (already posted):\n"
               + "\n".join(f"- {n}" for n in public_files or ["(none)"])
               + f"\n\nDESCRIPTION:\n{description[:20000]}\n\nReturn the JSON.")
    r = run_structured(_agent, message, RestrictedReading, label=f"Restricted docs {title[:40]}", max_attempts=2)
    text = _norm(description)
    if not r.restricted or not r.quote or _norm(r.quote) not in text:
        return None  # an unproven "restricted" would send a pointless email to a government inbox
    public = {_norm(n) for n in public_files or []}
    r.documents = [d for d in r.documents if _norm(d) and _norm(d) in text and _norm(d) not in public]
    if r.request_to and _norm(r.request_to) not in text:
        r.request_to = None
    if r.subject and _norm(r.subject) not in text:
        r.subject = None
    return r


def _field_value(label: str, card: dict) -> str:
    """Fill one requested field from the company's registered details, or leave a fill-in."""
    l = label.lower()
    town = (card.get("address_lines") or [None, None])[-1] or ""
    city_state = re.sub(r"\s+\d{5}(-\d{4})?$", "", town).strip()
    if "jwics" in l or "siprnet" in l or "classified" in l:
        return "[Insert JWICS email]"
    if "cage" in l:
        return card.get("cage") or "[Insert CAGE code]"
    if "uei" in l or "unique entity" in l:
        return card.get("uei") or "[Insert UEI]"
    if "city" in l or "state" in l or "location" in l:
        return city_state or "[Insert city, state]"
    if "address" in l and "email" not in l:
        return ", ".join(card.get("address_lines") or []) or "[Insert address]"
    if "email" in l:
        return "[Insert your email]"
    if "company" in l or ("name" in l and "contact" not in l):
        return card.get("name") or "[Insert company name]"
    if "phone" in l:
        return "[Insert phone]"
    return f"[Insert {label.strip().rstrip(':')}]"


def draft_request(reading: RestrictedReading, opp: dict, card: dict) -> dict:
    """The request email, from a template: To/Subject from the notice, details from the company."""
    company = card.get("name") or "[Insert company name]"
    sol = opp.get("solicitation_number")
    title = opp.get("title") or "this solicitation"
    subject = reading.subject or f"{sol + ' ' if sol else ''}{title}: Request for Restricted Solicitation Documents"
    docs = reading.documents or ["the restricted solicitation documents"]
    fields = reading.fields or ["Company Name", "CAGE Code", "City, State", "Email address"]
    lines = [
        "Good day,",
        "",
        f"{company} requests access to the restricted documents for {title}"
        + (f" ({sol})" if sol else "") + ":",
        "",
        *[f"- {d}" for d in docs],
        "",
        "Our details:",
        "",
        *[f"{f.strip().rstrip(':')}: {_field_value(f, card)}" for f in fields],
        "",
        "Please let us know if you need anything else to process this request.",
        "",
        "Thank you,",
        "[Insert your name]",
        company,
    ]
    return {
        "documents": reading.documents,
        "request_to": reading.request_to or opp.get("poc_email"),
        "subject": subject,
        "body": "\n".join(lines),
        "who_may_request": reading.who_may_request,
        "quote": reading.quote,
        "found_at": datetime.now(timezone.utc),
        "status": "drafted",
    }


def check_opportunity(opportunity_id: str, organization_id: str) -> dict | None:
    """Find withheld documents for one SAM.gov opportunity and store the drafted request on it.
    Returns the stored request, or None when nothing is withheld. Never raises."""
    from agent.company_profile import company_card
    from client.crm_store import get_crm_store
    from utils.sam_documents import list_attachments, notice_description

    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if not opp or opp.get("source") != "sam.gov" or not opp.get("notice_id"):
        return None
    try:
        raw = list_attachments(opp["notice_id"]) or []
        public = [a.get("name") for a in raw if a.get("name") and (a.get("accessLevel") or "public") == "public"]
        locked = [a.get("name") for a in raw if a.get("name") and (a.get("accessLevel") or "public") != "public"]
        try:
            reading = read_notice(opp.get("title") or "", notice_description(opp["notice_id"]), public)
        except Exception:  # noqa: BLE001 — the reading is extra; SAM's own marking below must survive it
            logger.warning("Restricted-documents reading failed for %s; using SAM.gov's marking only",
                           opportunity_id, exc_info=True)
            reading = None
        if locked:  # SAM itself marks these as controlled: no reading needed to know
            reading = reading or RestrictedReading(restricted=True, quote="")
            reading.documents = list(dict.fromkeys([*reading.documents, *locked]))
        existing = opp.get("restricted_documents") or {}
        if existing.get("status") and existing["status"] != "drafted":
            # A person has acted on this request (Outlook draft made, maybe sent): it is theirs.
            # Never rewrite or delete it; only say if the notice now lists documents they didn't ask for.
            asked = {_norm(d) for d in existing.get("documents") or []}
            more = [d for d in (reading.documents if reading else []) if _norm(d) not in asked]
            if more != (existing.get("new_documents") or []):
                existing = {**existing, "new_documents": more}
                crm.set_restricted_documents(opportunity_id, organization_id, existing)
            return existing
        if not reading:
            crm.set_restricted_documents(opportunity_id, organization_id, None)
            return None
        request = draft_request(reading, opp, company_card(organization_id))
        crm.set_restricted_documents(opportunity_id, organization_id, request)
        return request
    except Exception:  # noqa: BLE001 — this check must never cost an opportunity its verdict
        logger.exception("Restricted-documents check failed for %s", opportunity_id)
        return None
