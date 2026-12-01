"""The Contract reader — reads a won bid's files and lists the deliverables the contract will owe.

Where they live: the solicitation that became the contract almost always carries them — a CDRL
list (Exhibit A / DD Form 1423), Section F "Deliveries or Performance", a "Deliverables" table
in the PWS/SOW ("Monthly Status Report, due the 10th of each month"). The award document, when
it's uploaded, says the same thing again.

The output is a SUGGESTION list a person accepts or dismisses one by one; nothing is added to the
contract on the model's word. Every suggestion carries an exact quote, checked against the files
by code (the same proof gate as the Requirements reader): a quote that can't be found is kept
but flagged "check this", never silently trusted.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Literal

from agno.agent import Agent
from pydantic import BaseModel, Field

from agent.library_agent import _tokens
from agent.requirements_agent import _quoted
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

# Deliverable language — what the file gatherer reads first and keeps when a file is too long.
DELIVERABLE_FOCUS = re.compile(
    r"\bCDRLs?\b|DD\s*(form\s*)?1423|contract data requirements|data item|"
    r"\bdeliverables?\b|section f\b|deliveries or performance|"
    r"(monthly|weekly|quarterly|annual) (status |progress |financial |technical )?reports?|"
    r"status reports?|(due|submit\w*) (no later than|within|by) |\bNLT\b|"
    r"quality control plan|transition plan|management plan",
    re.I,
)


class SuggestedDeliverable(BaseModel):
    title: str = Field(description="Its name as the files give it, e.g. 'Monthly Status Report'")
    cdrl: str | None = Field(None, description="CDRL / data item number if stated, e.g. 'A001'")
    recipient: str | None = Field(
        None, description="Who receives it, as stated: 'COR', 'Contracting Officer', 'Program Manager'"
    )
    frequency: Literal["monthly", "quarterly", "once", "as_required"]
    due_day: int | None = Field(
        None, ge=1, le=28,
        description="For monthly/quarterly: the day of the month it's due, if the files state one "
                    "(e.g. 'by the 10th' -> 10). Null if not stated.",
    )
    due_rule: str | None = Field(
        None, description="The due-date rule in plain words, as stated: 'within 30 days after award', "
                          "'10th calendar day of the following month', 'with each invoice'",
    )
    quote: str = Field(description="5-30 words copied EXACTLY from the files, stating this deliverable")


class ContractReading(BaseModel):
    deliverables: list[SuggestedDeliverable] = Field(default_factory=list)
    summary: str = Field("", description="One or two sentences: what was found, and where")


def _instructions() -> str:
    schema = json.dumps(ContractReading.model_json_schema(), separators=(",", ":"))
    return f"""\
You are a government contracts administrator. You are given the files of ONE solicitation (and,
if present, its award). The contractor has WON it. List every deliverable the contractor will
owe the government AFTER award — the reports, plans and data items in the contract's delivery
schedule. These are what the contracts team will track month by month.

WHERE TO LOOK: a CDRL list (Exhibit A, DD Form 1423), Section F "Deliveries or Performance",
a deliverables table or paragraph in the PWS / SOW / PWS appendix, and the award if present.
If an amendment changes one, the newest wins.

INCLUDE: recurring reports (monthly status, financial, staffing), plans due after award (quality
control plan, transition plan, management plan), and one-time deliverables with a due rule.
EXCLUDE: anything due WITH THE PROPOSAL (volumes, resumes, forms), invoices themselves, and
general obligations that are not a delivered item ("maintain records", "comply with ...").

For each: title as written; cdrl if numbered; recipient as stated; frequency — "monthly",
"quarterly", "once" (a single delivery, even if revised later) or "as_required" (event-driven,
e.g. "within 24 hours of an incident"); due_day only when a day of the month is stated; due_rule
in the files' own words.

THE EVIDENCE RULE — checked by code: `quote` is 5-30 words copied EXACTLY from one place in the
files. Never paraphrase, never join separate passages. If nothing in the files is a post-award
deliverable, return an empty list and say so in summary. Never invent what is "typical".

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def build_contract_reader() -> Agent:
    return Agent(
        name="Contract reader",
        model=get_chat_llm_agno(model=settings.REQUIREMENTS_MODEL, max_tokens=12000,
                                reasoning_effort="low"),
        instructions=_instructions(),
    )


def read_contract(title: str, files_text: str) -> tuple[ContractReading, list[bool]]:
    """Read a won bid's files into suggested deliverables + whether each quote was found."""
    message = f"CONTRACT: {title}\n\nFILES:\n{files_text}\n\nReturn the JSON."
    reading = run_structured(build_contract_reader, message, ContractReading,
                             label=f"Contract read {title[:50]}")
    # De-duplicate: the same CDRL often appears in the list AND the PWS.
    seen: set[str] = set()
    kept: list[SuggestedDeliverable] = []
    for d in reading.deliverables:
        key = (d.cdrl or "").upper() or re.sub(r"\W+", " ", d.title.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        kept.append(d)
    reading.deliverables = kept
    # _quoted compares against the files reduced to plain lower-case words (parser markup,
    # curly quotes and line breaks removed) — passing the raw text failed every real quote.
    doc = _tokens(files_text)
    verified = [_quoted(d.quote, doc) for d in kept]
    logger.info("Contract read %s: %d deliverable(s), %d quote(s) confirmed",
                title[:50], len(kept), sum(verified))
    return reading, verified
