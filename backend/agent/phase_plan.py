"""Every phase of a bid, not just what is due now.

The Requirements agent lists what must be handed in with THIS offer. Many solicitations run in
rounds (white paper -> pitch -> full proposal; or one submission), and each round has its own
documents, rules and bans: CNECTS forbids past performance in the Phase I white paper and asks
for it in Phase II. The whole-package builder needs all of it, per phase, so a rule for one
round is never applied to another.

Everything is read from the solicitation and carries the words it came from; code checks those
words are really there, and what can't be confirmed is kept and flagged, as in models/requirements.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Literal, Optional

from agno.agent import Agent
from pydantic import BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from models.requirements import ItemKind, Production
from utils.structured import run_structured

logger = logging.getLogger(__name__)


class PhaseItem(BaseModel):
    """One thing a phase needs: a document to submit, a deck to present, a form, an email."""

    title: str = Field(description="Short name, as the solicitation names it")
    kind: ItemKind
    production: Production = Field("write", description="write = we draft it; sign = a person signs or "
                                   "attests; price = the figures themselves (a rate schedule, a price table), which "
                                   "the pricing tool fills and NO writer ever sees; provide = an existing "
                                   "company document")
    output: Literal["document", "slides", "form", "email"] = Field(
        "document", description="slides for a pitch or briefing deck; form for a government form to "
                                "complete; email for a required email; otherwise document")
    detail: str = Field("", description="What it must contain: every required element, in the solicitation's order")
    page_limit: Optional[str] = Field(None, description="As stated, with what is excluded")
    format: Optional[str] = Field(None, description="Required file type, template or layout rule")
    file_name: Optional[str] = Field(None, description="The file-naming rule for this item, word for word, if one is stated")
    part_of: Optional[str] = Field(None, description="When the solicitation puts this INSIDE another file (a tab or "
                                   "section of a quote, volume or proposal), that file's item title, exactly. Null "
                                   "when it is handed in as a file of its own")
    source_ref: Optional[str] = None
    needs_restricted: bool = Field(False, description="True if it cannot be completed without documents the "
                                   "notice withholds (CUI, bidders' library) or without work done WITH the government")
    quote: str = Field("", description="5-30 words copied exactly from the files that ask for it")
    verified: bool = True


class Phase(BaseModel):
    name: str = Field(description="As the solicitation names it, e.g. 'Phase I - White Paper'")
    order: int
    due: Optional[str] = Field(None, description="Date, time and zone as written; null if set later")
    due_now: bool = Field(description="True only for the round whose deadline is stated in the files")
    reached_by: str = Field("", description="Who takes part: everyone, or by invitation after the round before")
    format_rules: str = Field("", description="Page size, margins, font, length, file type and size for THIS phase")
    prohibited: list[str] = Field(default_factory=list, description="CONTENT that must not appear in this phase's documents, verbatim")
    allowed_here: list[str] = Field(default_factory=list, description="What this phase asks for that an earlier "
                                    "phase banned (e.g. past experience, personnel)")
    notes: str = Field("", description="Anything else a writer must know about this round: who may attend, time limits")
    items: list[PhaseItem] = Field(default_factory=list)
    quote: str = Field("", description="5-30 words copied exactly that establish this phase")
    verified: bool = True


class Factor(BaseModel):
    name: str
    importance: Optional[str] = None
    description: str = Field("", description="What the factor measures, in the solicitation's words")
    quote: str = ""
    verified: bool = True


class ScoredPoint(BaseModel):
    """One thing the solicitation says a good response shows: a line an evaluator checks off."""

    id: str = Field(description="The solicitation's own paragraph number if it has one, else a short id")
    group: str = Field("", description="The heading it sits under")
    text: str


class BidPhases(BaseModel):
    summary: str = Field(description="2-3 plain sentences: how many rounds, what each is, what is due now")
    phases: list[Phase]
    factors: list[Factor] = Field(default_factory=list, description="Evaluation factors, in order of importance")
    rating_scale: str = Field("", description="How submissions are rated or categorised, and what each rating requires")
    scored_points: list[ScoredPoint] = Field(default_factory=list)
    eligibility: list[str] = Field(default_factory=list, description="Gates the company must meet to be "
                                   "considered (registrations, assessments, set-aside, certifications)")
    cover_requirements: list[str] = Field(default_factory=list, description="What a cover page or cover sheet must carry")
    ai_rules: str = Field("", description="Any rule on AI-generated content and required disclosure, summarised")
    pricing_files: list[str] = Field(default_factory=list, description=(
        "The names of the files a pricing analyst needs to work out the staffing and the price, copied "
        "EXACTLY from the '===== FILE: name =====' headings: the statement of work or PWS that defines "
        "the work, labor category descriptions, the pricing template or CLIN schedule, staffing or "
        "level-of-effort tables, wage determinations. Newest version only. Leave out Q&A, forms, "
        "clearance and reading-room instructions, slides. Empty if no file bears on staffing or price."))
    pricing_why: str = Field("", description="One plain sentence: why those files are the ones to price from")


def _instructions() -> str:
    schema = json.dumps(BidPhases.model_json_schema(), separators=(",", ":"))
    return f"""\
You are a proposal manager reading ONE government solicitation package. Lay out EVERY round of
the competition from now to award, so a team can prepare the whole response at once.

phases - one entry per round, in order. A solicitation with a single submission has ONE phase.
For each: its name as written, when it is due (only if the files state it), who reaches it, the
format rules for THAT round, what is banned in that round and what it newly allows, and items.
Rules differ by round: never copy one round's page limit or ban onto another.
`prohibited` is only CONTENT that must not appear in that round's documents (past performance,
personnel qualifications, pricing in an addendum, marketing material). How to deliver it (no
email, no hard copies, late rules), who may attend, and data-handling rules go in `notes`.

items - everything that round needs, each as its own item:
- every document to submit (white paper, addendum, technical proposal, plans such as staffing,
  retention, management, quality assurance, a draft work statement), with every element it must
  contain listed in `detail` in the solicitation's order. When the solicitation names several
  documents in one sentence ("the PWS, Staffing Plan, Retention Plan, Management Plan and
  QASP"), each named document is its OWN item, never one combined "package" item;
- AN ITEM IS A FILE THE GOVERNMENT RECEIVES, NOT A PART OF ONE. When the solicitation asks for
  one file that holds several parts (a "Technical Quote" with tabs for the work plan, quality
  assurance plan, schedule, supervisor, past performance, similar experience, resources and
  licenses; a "Volume I" with its sections), and above all when one page limit covers the whole
  file, that file is ONE item: list every part in its `detail`, in the solicitation's order, and
  do NOT also list a part as an item. If you do list a part, set its `part_of` to the file's
  title. A checklist the government fills in or uses to check the offer is a part of the file
  that answers it, not a separate document, unless the solicitation says to submit it on its own;
  This folds TABS AND SECTIONS into their file and nothing else. A proposal made of VOLUMES
  ("Volume I - Technical and Management", "Volume II - Schedule", "Volume III - Price",
  "Volume IV - Past Performance") is NOT one file: every volume is its own item under its own
  name, never one "Full Proposal" item, and so is every attachment, template, plan or form the
  solicitation names or numbers for separate completion (a compliance matrix attachment, a
  résumé template, a questionnaire). When the files do not say a part sits inside another
  file, it is its own item;
- a presentation or pitch (output "slides"), with its time limit and required content;
- forms and signed statements (production "sign", output "form");
- prices (production "price"). A price item is never given to a writer, so it must hold figures
  only. A price or cost VOLUME usually also asks for writing: past performance, assumptions and
  basis of estimate, subcontractor information, financial and organisational statements, conflict
  of interest, agreement to terms. Such a volume is TWO kinds of item: the volume itself, under
  its own name, production "write", with every written part in its `detail` in order, a line
  saying which priced sheets go in it, and that no price figure is to be written; and each priced
  sheet the solicitation names (a schedule of rates, a price table), production "price" (if it
  names none, one item "<the volume's name> - Prices"). A volume that is only figures is one
  "price" item;
- required emails, such as a receipt confirmation (output "email").
Set needs_restricted when the item can't be finished from the public files: it depends on
withheld documents, on site visits, or is developed together with the government.

factors and rating_scale - the evaluation factors in order of importance with what each measures,
and how a submission is rated or categorised (e.g. what "Recommended" requires).

scored_points - every line the solicitation says a strong or acceptable response will show or
address (lists such as "the offeror's white paper will adequately: ..."). One entry per LOWEST-
LEVEL line, with its own paragraph number as id. A heading that has lines beneath it is NOT a
point: its lines are (a heading "Provide a transition plan" with eleven lines under it gives
eleven points, with the heading as their `group`). Do not summarise, merge or stop early: an
evaluator ticks each one, and a long list of a hundred lines is expected. If the solicitation
has no such list, use the requirements each evaluated section must answer.

eligibility, cover_requirements, ai_rules - as the files state them.
pricing_files, pricing_why - which of the files define the work to be priced (see the schema). A
person will never pick these: the pricing tool is sent exactly the files you name.

EVIDENCE - checked by code: every phase, item and factor needs `quote`, 5-30 words copied EXACTLY
from one place in the files. If something is not stated, leave it null or empty. Never guess and
never fill in what is typical.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _prove(bid: BidPhases, source: str) -> int:
    """Flag every quote that isn't in the files. Returns how many were flagged."""
    text, flagged = _norm(source), 0
    for thing in [*bid.phases, *bid.factors, *(i for p in bid.phases for i in p.items)]:
        thing.verified = bool(thing.quote) and _norm(thing.quote) in text
        flagged += not thing.verified
    return flagged


def fold_parts(bid: BidPhases) -> int:
    """Fold every item marked as a part of another file into that file, and return how many.

    A quote of one 35-page file with eight tabs was once read as the file AND each tab: the
    tabs were written twice, in different words, and the copies disagreed (2027-01-01). The
    part's contents are kept, as a section the file must hold; only the second document goes.
    A part whose file is not on the list stays as it is: better written twice than not at all."""
    folded = 0
    for phase in bid.phases:
        files = {_norm(i.title): i for i in phase.items if not i.part_of}
        keep = []
        for item in phase.items:
            home = files.get(_norm(item.part_of or "")) if item.part_of else None
            # Prices stay apart (a price never goes inside a technical file), and so does what
            # a person signs or the company attaches. Nor does writing go inside a price item: no
            # writer is given one, so the part would never be written (2027-01-01: the past
            # performance of a price volume).
            if (home is None or home is item or home.production == "price"
                    or item.production != "write" or item.output != "document"):
                keep.append(item)
                continue
            if _norm(item.title) not in _norm(home.detail):
                home.detail = (home.detail.rstrip() + f"\n\nAlso inside this file: {item.title}"
                               + (f" ({item.detail.strip()})" if item.detail.strip() else "")).strip()
            folded += 1
        phase.items = keep
    return folded


def _agent() -> Agent:
    return Agent(
        name="PhasePlan",
        # The writer's model, on purpose: this reading decides what gets written for every round,
        # and a solicitation that requires an AI disclosure then has one model to name.
        model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=60000,
                                reasoning_effort="low", timeout=600),
        instructions=_instructions(),
    )


def read_phases(title: str, files_text: str) -> BidPhases:
    """Read one package into its rounds, then check every quote against the files."""
    message = f"SOLICITATION: {title}\n\nFILES:\n{files_text}\n\nReturn the JSON."
    bid = run_structured(_agent, message, BidPhases, label=f"Phases {title[:50]}", max_attempts=2)
    bid.phases.sort(key=lambda p: p.order)
    flagged = _prove(bid, files_text)
    folded = fold_parts(bid)
    if folded:
        logger.info("Phases %s: %d part(s) folded into the file that holds them", title[:50], folded)
    if flagged:
        logger.info("Phases %s: %d quote(s) not found in the files", title[:50], flagged)
    return bid
