"""One plan for the whole bid, decided once, that every document is then written from.

Written one at a time, a bid's documents each made their own choices: the résumés named a
program manager while the personnel form left the name blank; a methodology's letters were
spelled out two ways. A bid in rounds makes that worse, because the pitch and the full proposal
must say what the white paper said. So the solution, its innovations, the targets, the schedule,
the people, the past contracts and the company's own terms are settled HERE, with their sources,
and handed to each writer as the thing not to contradict.

A fact about the company's record carries the file it came from and the exact words; code checks
them against that file. What fails the check is kept out of the plan the writers see.
"""
from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Literal, Optional

from agno.agent import Agent
from pydantic import BaseModel, Field

from agent.company_profile import company_context
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)


class Sourced(BaseModel):
    """A fact about the company, with where it is written."""

    text: str
    file_id: str = Field(description="The library file id it came from")
    quote: str = Field(description="5-40 words copied exactly from that file")
    verified: bool = False  # set by code


class Innovation(BaseModel):
    name: str
    problem: str = Field(description="The customer's problem it ends, in the customer's own words or example")
    how: str = Field(description="How it works, step by step, in 2-4 sentences")
    different: str = Field(description="What is different from what any competent bidder would offer")
    government_sees: str = ""
    live_by: str = Field("", description="When it is in use, relative to award or a named milestone")
    fallback: str = Field("", description="What still works if it fails or isn't approved")
    measure: str = Field(description="The target that shows it worked")
    maturity: Literal["fielded", "proposed", "new"] = Field(
        description="fielded = the library shows it in use on a contract; proposed = the company has "
                    "offered or piloted it; new = designed for this bid")
    source: Optional[Sourced] = None


class Target(BaseModel):
    outcome: str
    target: str
    by_when: str = ""
    measured_by: str = ""
    basis: Literal["solicitation", "company", "proposed"] = Field(
        description="solicitation = the files state it; company = a past proposal or result states it; "
                    "proposed = set for this bid, for the company to accept")
    reasoning: str = Field("", description="For 'proposed': why this number is reachable")


class Saving(BaseModel):
    what: str = Field(description="Where time or cost comes out")
    arithmetic: str = Field(description="The working, from solicitation numbers and labelled assumptions")
    assumptions: list[str] = Field(default_factory=list)


class Person(BaseModel):
    role: str
    name: Optional[str] = Field(None, description="Null unless the library names a fitting person")
    why: str = ""
    source: Optional[Sourced] = None


class Reference(BaseModel):
    name: str
    contract_number: Optional[str] = None
    customer: str = ""
    value: Optional[str] = None
    period: Optional[str] = None
    rating: Optional[str] = Field(None, description="A real rating only (CPARS, award fee), as the file words it")
    why_relevant: str = Field(description="Size, rating and management problems that match this bid; say what differs")
    facts: list[Sourced] = Field(default_factory=list)


class Method(BaseModel):
    """A named company method, tool or board, to be written the same way everywhere."""

    name: str
    meaning: str = Field(description="What it stands for or does, copied EXACTLY as the company writes it")
    source: Sourced


class Product(BaseModel):
    """One of the company's own products or platforms, and whether it belongs in THIS offer."""

    name: str
    does: str = Field(description="What the product does, as the company's own documents describe it")
    fits: bool = Field(description="True only if it does something this solicitation asks for")
    requirement: str = Field("", description="If it fits: the solicitation's own words for what it would deliver")
    role: str = Field("", description="If it fits: its part in the offer, in one sentence")
    why_not: str = Field("", description="If it does not fit: why, in one sentence")
    maturity: Literal["fielded", "proposed", "new"] = "proposed"
    source: Optional[Sourced] = None


class Area(BaseModel):
    name: str = Field(description="A capability area or section the solicitation asks for, in its words")
    approach: str = Field(description="What the company will do, in 3-6 sentences a writer can expand")


class MasterPlan(BaseModel):
    offer: str = Field(description="One sentence: what the company offers this customer")
    themes: list[str] = Field(description="3-4 outcomes the customer is counting on, each a short phrase plus one line")
    areas: list[Area]
    products: list[Product] = Field(default_factory=list, description="Every company product or platform the "
                                    "library describes, each judged for this bid")
    innovations: list[Innovation] = Field(description="2-4, strongest first")
    targets: list[Target]
    savings: list[Saving] = Field(default_factory=list)
    schedule: list[str] = Field(default_factory=list, description="'when: milestone' lines, in order, in the "
                                "customer's calendar (fiscal year and month where asked)")
    people: list[Person] = Field(default_factory=list)
    references: list[Reference] = Field(default_factory=list, description="The 2-4 past contracts to cite wherever allowed")
    methods: list[Method] = Field(default_factory=list)
    company_facts: list[Sourced] = Field(default_factory=list, description="Legal name, address, CAGE, UEI, size and "
                                         "status, clearances, certifications, points of contact")
    doubt: str = Field("", description="The doubt an evaluator will have about this company for this job, and the "
                                       "mechanism that answers it without naming or implying a partner")
    risks: list[str] = Field(default_factory=list, description="'risk: mitigation' lines")
    decisions: list[str] = Field(default_factory=list, description="What only the company can decide or attest "
                                 "before submission: price, teaming, conflicts of interest, signers, reviews")
    never_say: list[str] = Field(default_factory=list, description="Claims the documents must not make, with why")


def _instructions(company: str, profile: str) -> str:
    schema = json.dumps(MasterPlan.model_json_schema(), separators=(",", ":"))
    return f"""\
You are the capture manager for {company}. Before anyone writes, you settle the plan for the
WHOLE bid: every round, every document. The writers will follow it and must not contradict it.

COMPANY (from its registration; its own documents in the library have more):
{profile}

HOW TO WORK
1. Read the solicitation: the problem in the customer's own words and examples, every round, how
   it is scored and each line an evaluator checks.
2. Research the library before deciding anything: list the files, run at least ten searches
   across the scored areas, and read whole the past proposals closest to this work. Note the
   company's named methods, tools and boards EXACTLY as it writes them.
3. Decide, then return the plan.

RULES
- areas: one per capability area or required section, in the solicitation's order and words.
- products: find every product or platform of the company's own in the library and judge each
  against THIS solicitation. It fits only when it does something the solicitation asks for: give
  the solicitation's words for that requirement and the library's words for what the product
  does (`source`). When one fits, build the offer around it: name it in `offer`, give it its
  role in the matching `areas`, and state its maturity as the library shows it. When it only
  sounds related, set fits false and say why: a product forced into an offer reads as a sales
  pitch and costs trust. Never stretch a product to fit, and never leave out one that does.
- innovations: two to four ideas that remove work for this customer, starting from its worst
  problems. If any bidder would offer it (one service desk, change control, career ladders), it
  is an approach, not an innovation. Set maturity honestly: "fielded" only when the library shows
  it in use on a contract; a tool the company has proposed or piloted is "proposed".
- targets: every main benefit AND every innovation gets what is measured, the target, by when
  and how. basis "solicitation" or "company" only when a source states it; otherwise "proposed"
  with the reasoning. Never state a baseline or current performance no source gives.
  EVERY target is a NUMBER now (a percentage, a count, a time limit). "Set at phase-in" or
  "agreed with the Government" is not a target and will be scored as nothing. Where the starting
  point is unknown, make it relative so it needs no baseline: "30% fewer within six months,
  against the baseline measured in the first 30 days". An innovation's `measure` is one of these
  numbers too.
- people: list EVERY role the bid's organisation has (program manager, each lead), once, with the
  exact title every document will use. Writers may not add or rename roles.
- schedule: give each step that documents will mention its timing ("before award", "at Phase III
  invitation", a month), including when hiring starts. Writers may not move them.
- savings: show the working from solicitation numbers and labelled assumptions. No dollar
  figures and no total price.
- people: name a person only when the library shows someone fitting the role; else leave name null.
- references: choose like an evaluator: size close to this contract, a real rating, the risks
  the customer named, recency. Say plainly what differs.
- methods and company_facts and every reference fact need `source`: the library file id and
  5-40 words copied EXACTLY from that file. Code checks them; an unproven fact is dropped.
- decisions: everything only the company can decide or attest. never_say: claims to avoid, such
  as promising what a third party (an incumbent, the government) will do, or describing a
  proposed tool as fielded.
- Use only the solicitation files given and the library. Never guess what withheld documents say.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _prove(plan: MasterPlan, organization_id: str) -> dict:
    """Check every sourced fact against its file. Unproven ones are removed; returns the tally."""
    from client.library_store import get_library_store

    store, texts = get_library_store(), {}

    def ok(s: Sourced | None) -> bool:
        if s is None or not s.file_id or not s.quote:
            return False
        if s.file_id not in texts:
            texts[s.file_id] = _norm(store.source_text(organization_id, s.file_id) or "")
        s.verified = bool(texts[s.file_id]) and _norm(s.quote) in texts[s.file_id]
        return s.verified

    dropped: list[str] = []
    for m in list(plan.methods):
        if not ok(m.source):
            plan.methods.remove(m)
            dropped.append(f"method: {m.name}")
    for f in list(plan.company_facts):
        if not ok(f):
            plan.company_facts.remove(f)
            dropped.append(f"company fact: {f.text[:80]}")
    for r in plan.references:
        for f in list(r.facts):
            if not ok(f):
                r.facts.remove(f)
                dropped.append(f"{r.name}: {f.text[:80]}")
    for r in list(plan.references):
        if not r.facts:  # a reference with nothing proven is not one to cite
            plan.references.remove(r)
            dropped.append(f"reference: {r.name}")
    for p in plan.people:
        if p.name and not ok(p.source):
            dropped.append(f"person: {p.name} as {p.role}")
            p.name, p.source = None, None
    for pr in plan.products:
        if pr.fits and not ok(pr.source):  # a product in the offer needs the company's own words for what it does
            pr.fits, pr.why_not = False, "the library passage describing it could not be confirmed"
            dropped.append(f"product: {pr.name}")
        elif pr.fits and pr.maturity == "fielded":
            pr.maturity = "proposed" if not pr.source or not pr.source.verified else pr.maturity
    for i in plan.innovations:
        if i.maturity == "fielded" and not ok(i.source):
            i.maturity = "proposed"  # "in use on a contract" needs the contract's own words
            dropped.append(f"fielded claim: {i.name}")
    return {"dropped": dropped}


def build_master_plan(organization_id: str, opp: dict, bid: dict, source_text: str,
                      employee_email: str | None = None, on_search=None, team: str = "",
                      market: str = "") -> tuple[MasterPlan, dict]:
    """Research the library and settle the plan. Returns (plan, {"dropped": [...]})."""
    from agent.document_writer import document_tools
    from utils.library_tools import library_tools
    from utils.team import subcontractor_tools

    company, profile = company_context(organization_id)
    workdir = Path(tempfile.mkdtemp(prefix="masterplan_"))
    lister, reader = document_tools(organization_id, employee_email, workdir, on_search)[:2]

    def build() -> Agent:
        return Agent(
            name="MasterPlan",
            model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=60000,
                                    reasoning_effort=settings.WRITER_EFFORT, timeout=900),
            tools=[*library_tools(organization_id, employee_email, on_call=on_search), lister, reader,
                   *(subcontractor_tools(organization_id, str(opp.get("id") or ""), on_search) if team else [])],
            instructions=_instructions(company, profile),
            additional_context=f"SOLICITATION FILES:\n{source_text}",
            tool_call_limit=60,
        )

    brief = (f"BID: {opp.get('title')} ({opp.get('solicitation_number') or 'no number'}), "
             f"{opp.get('agency') or ''}\n\nROUNDS, DOCUMENTS AND SCORING (read from the solicitation):\n"
             f"{json.dumps(bid, default=str)[:60000]}{team}{market}\n\nResearch, decide, and return the plan as JSON.")
    plan = run_structured(build, brief, MasterPlan, label=f"Master plan {str(opp.get('title'))[:40]}",
                          max_attempts=2)
    report = _prove(plan, organization_id)
    if report["dropped"]:
        logger.info("Master plan: dropped %d unproven item(s)", len(report["dropped"]))
    return plan, report


# ---- a person's changes to a settled plan (the Solution tab) ---------------------------------
# The browser sends the plan back with its changes. Nothing it says about proof is believed: a
# row keeps the `source` and `verified` the server gave it (matched by `_i`, its place in the
# stored plan), and a row the person added carries none. What a person may change is wording,
# and which rows stay. What they may not do is make an unproven thing read as proven.

def _t(value, limit: int = 4000) -> str:
    return str(value if value is not None else "").strip()[:limit]


def _lines(value, cap: int = 60) -> list[str]:
    return [s for s in (_t(v, 1500) for v in (value if isinstance(value, list) else [])) if s][:cap]


def _pairs(stored: list, sent, fields: tuple[str, ...], new=None, cap: int = 60) -> list[tuple]:
    """The stored rows the person kept, in their order, with their wording for `fields`; plus
    rows they added, when `new` makes one. A row naming no stored place is dropped otherwise.
    Each comes with what the browser sent for it, and whether a stored row was reworded."""
    out, seen = [], set()
    for row in (sent if isinstance(sent, list) else [])[:cap]:
        if not isinstance(row, dict):
            continue
        i = row.get("_i")
        if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(stored) and i not in seen:
            seen.add(i)
            item = stored[i].model_copy(deep=True)
        elif i is None and new is not None:
            item = new()
        else:
            continue
        reworded = False
        for f in fields:
            # Wording sent back as it was stored is left exactly as stored: tidying it here
            # would change the plan's text, and a changed plan rewrites every document.
            if f in row and row[f] != getattr(item, f):
                setattr(item, f, _t(row[f]))
                reworded = True
        out.append((item, row, reworded and i is not None))
    return out


def _rows(stored: list, sent, fields: tuple[str, ...], new=None) -> list:
    return [item for item, _, _ in _pairs(stored, sent, fields, new)]


def apply_edits(plan: MasterPlan, edits: dict) -> MasterPlan:
    """The plan with a person's changes. Only the parts present in `edits` change."""
    p = plan.model_copy(deep=True)
    if "offer" in edits and edits["offer"] != plan.offer:
        p.offer = _t(edits["offer"]) or p.offer  # a plan always says what is offered
    if "doubt" in edits and edits["doubt"] != plan.doubt:
        p.doubt = _t(edits["doubt"])
    for f in ("themes", "schedule", "risks", "decisions", "never_say"):
        if f in edits and edits[f] != getattr(plan, f):
            setattr(p, f, _lines(edits[f]))
    if "areas" in edits:
        p.areas = [a for a in _rows(plan.areas, edits["areas"], ("name", "approach"),
                                    lambda: Area(name="", approach="")) if a.name and a.approach]
    if "innovations" in edits:
        text = ("name", "problem", "how", "different", "government_sees", "live_by", "fallback", "measure")
        p.innovations = []
        for item, _, reworded in _pairs(plan.innovations, edits["innovations"], text,
                                        lambda: Innovation(name="", problem="", how="", different="",
                                                           measure="", maturity="new")):
            if reworded:  # the library's proof was of the idea as it was worded, not as it now reads
                item.source = None
                item.maturity = "proposed" if item.maturity == "fielded" else item.maturity
            if item.name:
                p.innovations.append(item)
    if "targets" in edits:
        p.targets = []
        for item, _, reworded in _pairs(plan.targets, edits["targets"], ("outcome", "target", "by_when", "measured_by"),
                                        lambda: Target(outcome="", target="", basis="proposed")):
            if reworded:  # no source states the new number
                item.basis = "proposed"
            if item.outcome and item.target:
                p.targets.append(item)
    if "people" in edits:
        people = []
        for person, sent, _ in _pairs(plan.people, edits["people"], ("role", "why"), lambda: Person(role="")):
            if "name" in sent and (sent["name"] or None) != person.name:
                name = _t(sent["name"], 200) or None
                if name != person.name:  # the library's proof was for the name it gave, not this one
                    person.name, person.source = name, None
            if person.role:
                people.append(person)
        p.people = people
    # Proven rows can be left out, never reworded: their words are the file's.
    for f in ("references", "methods", "company_facts", "savings"):
        if f in edits:
            setattr(p, f, _rows(getattr(plan, f), edits[f], ()))
    if "products" in edits and isinstance(edits["products"], list):
        for row in edits["products"]:
            i = row.get("_i") if isinstance(row, dict) else None
            if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(p.products) \
                    and row.get("fits") is False and p.products[i].fits:
                p.products[i].fits = False
                p.products[i].why_not = "Left out of this offer by your team."
    return p


def proven_facts(plan: MasterPlan) -> str:
    """The company facts in the plan that code found, word for word, in the library file cited.
    The reviewer is told these, so a true statement about the company isn't called unsupported."""
    facts = [*plan.company_facts, *[f for r in plan.references for f in r.facts],
             *[x.source for x in plan.products if x.fits and x.source],
             *[m.source for m in plan.methods], *[i.source for i in plan.innovations if i.source],
             *[p.source for p in plan.people if p.source]]
    return "\n".join(f"- {f.text} (the file says: \"{f.quote}\")" for f in facts if f and f.verified)


def plan_text(plan: MasterPlan) -> str:
    """The plan as the writers read it."""
    def src(s: Sourced | None) -> str:
        return f" [file {s.file_id}: \"{s.quote}\"]" if s and s.verified else ""

    out = [f"OFFER: {plan.offer}", "", "THEMES (use these, in these words):", *[f"- {t}" for t in plan.themes],
           "", "APPROACH BY AREA:"]
    out += [f"- {a.name}: {a.approach}" for a in plan.areas]
    fit, unfit = [x for x in plan.products if x.fits], [x for x in plan.products if not x.fits]
    if fit:
        out += ["", "THE COMPANY'S OWN PRODUCTS IN THIS OFFER (build the approach around them, at this maturity):"]
        out += [f"- {x.name} [{x.maturity}]: {x.does} Delivers: \"{x.requirement}\". Role: {x.role}{src(x.source)}" for x in fit]
    if unfit:
        out += ["", "COMPANY PRODUCTS THAT DO NOT FIT THIS BID (do not mention them):"]
        out += [f"- {x.name}: {x.why_not}" for x in unfit]
    out += ["", "INNOVATION TO DRIVE OUTCOMES (the same innovations in every document, shown in an exhibit "
                "with that title; maturity is binding):"]
    for i in plan.innovations:
        out.append(f"- {i.name} [{i.maturity}]: ends \"{i.problem}\". How: {i.how} Different because: {i.different} "
                   f"Government sees: {i.government_sees} Live by: {i.live_by} If it fails: {i.fallback} "
                   f"Measure: {i.measure}{src(i.source)}")
    out += ["", "TARGETS (same numbers everywhere, always WITH the number; 'proposed' ones are targets, "
                "never results; never replace a number with 'to be set later'):"]
    out += [f"- {t.outcome}: {t.target}{', ' + t.by_when if t.by_when else ''} (measured by {t.measured_by}; "
            f"{t.basis})" for t in plan.targets]
    if plan.savings:
        out += ["", "VALUE (show this working; no dollar figures, no total price):"]
        out += [f"- {s.what}: {s.arithmetic} Assumptions: {'; '.join(s.assumptions)}" for s in plan.savings]
    out += ["", "SCHEDULE (the timing of each step is binding in every document):", *[f"- {s}" for s in plan.schedule]]
    out += ["", "PEOPLE (the complete organisation: use these roles and names and no others, add none, "
                "rename none; a role with no name stays a role):"]
    out += [f"- {p.role}: {p.name or '(not named: describe the role)'}{src(p.source)}" for p in plan.people]
    out += ["", "PAST CONTRACTS TO CITE (only where this round allows past performance):"]
    for r in plan.references:
        out.append(f"- {r.name} {r.contract_number or ''}, {r.customer}, {r.value or ''}, {r.period or ''}, "
                   f"rating: {r.rating or 'none on file'}. Why: {r.why_relevant}")
        out += [f"    * {f.text}{src(f)}" for f in r.facts]
    out += ["", "THE COMPANY'S OWN TERMS (write them exactly like this, every time):"]
    out += [f"- {m.name}: {m.meaning}{src(m.source)}" for m in plan.methods]
    out += ["", "COMPANY FACTS:", *[f"- {f.text}{src(f)}" for f in plan.company_facts]]
    out += ["", f"THE EVALUATOR'S DOUBT AND OUR ANSWER: {plan.doubt}", "", "RISKS:", *[f"- {r}" for r in plan.risks]]
    out += ["", "ONLY THE COMPANY CAN DECIDE OR ATTEST (leave as fill-ins, never state as done):",
            *[f"- {d}" for d in plan.decisions]]
    out += ["", "NEVER SAY:", *[f"- {n}" for n in plan.never_say]]
    return "\n".join(out)
