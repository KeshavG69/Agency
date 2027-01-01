"""The Capability agent — maps what a solicitation asks for to what our library proves we can do.

Two passes:
  1. Extract: read the solicitation, list the areas of work and their requirements (each with the
     exact words it came from), and the government contacts it names.
  2. Research and score: one agent per area researches the library like a capture manager
     (searches with several phrasings, reads the closest past proposals and write-ups whole;
     past PROPOSALS count as the company's own statement of what it can do), picks the evidence
     and proposes a score from 1 to 5. Until 2026-12-10 code ran one search per requirement and
     showed the model the top three passages: it missed most of what the library held (Parth:
     TeraSense's HAZMAT proposal never reached the HAZMAT requirement), 27 of 30 came out gaps.

Then code decides. Every requirement quote is checked against the solicitation, every piece of
evidence against the library file it names (quote verbatim, nothing in the claim the file
doesn't say), and the
score is capped by what the proven evidence allows — RUBRIC in models/capability.py. A model can
lower a score but never lift one past its proof, so a 5 always has a recent contract behind it.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from agno.agent import Agent
from pydantic import BaseModel, Field

from agent.library_agent import _tokens
from agent.proposal_grounding import _Grounder, _norm
from agent.requirements_agent import _quoted
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from models.capability import (
    RUBRIC,
    AreaScores,
    CapArea,
    CapRequirement,
    Evidence,
    Extraction,
)
from utils.structured import run_structured

logger = logging.getLogger(__name__)

_MAX_REQUIREMENTS = 40
_RECENT_YEARS = 3
# Our own drafts can end up in the library; their review markers give them away, and a draft
# Collecct wrote is never proof of work the company did.
_DRAFT = re.compile(r"\[(?:CHECK|NEEDS):")


# ---- pass 1 -------------------------------------------------------------------------------
def _extract_instructions() -> str:
    schema = json.dumps(Extraction.model_json_schema(), separators=(",", ":"))
    return f"""\
You are a capture manager for a government contractor. From ONE solicitation package, list what
the government wants the contractor to DO and to HAVE, so the company can rate itself against it.

areas — group the work into 3-8 areas, named the way the solicitation names them (e.g. "Service
Desk", "Cybersecurity", "Program Management"). Under each, list its requirements: the tasks in the
PWS/SOW/Statement of Objectives, and the qualifications the contractor must have (key personnel
qualifications, clearances, certifications such as CMMI, ISO or FedRAMP, required tools, required
experience). One requirement per line, in plain words. At most {_MAX_REQUIREMENTS} in total: merge
small related tasks rather than dropping them.

Write each requirement as something the company must be able to DO or HAVE.

For a contract that buys people (labor categories, positions, FTEs): one area per position
(positions doing the same job together, e.g. "Logistician II/III (MRR)"), named as the
solicitation names it. In each: one requirement for the WORK the position does, in the
solicitation's terms ("HAZMAT documentation: safety data sheets, manifests, tracking"), then one
requirement per named qualification it must bring (a specific system, certification, clearance
or years of experience). Then one or two areas for the contract as a whole (staffing and
transition, program management and reporting, security and onboarding).

Do NOT list submission instructions (page limits, volumes, forms, due dates, when resumes are
handed in): those are handled elsewhere. Do NOT list contract terms the company can't be
stronger or weaker at: period of performance, option periods, contract type, place of
performance (on-site, telework), hours of operation, clauses, invoicing or other administrative
rules. Do NOT list what is NOT required ("no clearance is required"), how the government will
evaluate, or anything conditional on a choice the company hasn't made ("if you use a major
subcontractor…").

contacts — every government person the files name for this solicitation: contracting officer,
contract specialist, COR, with email and phone exactly as written. Never invent one.

THE EVIDENCE RULE — checked by code: every requirement and contact needs `quote`: 5-30 words
copied EXACTLY from the files, from one place. Copy, never paraphrase.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def extract(title: str, source_text: str) -> Extraction:
    def build() -> Agent:
        return Agent(
            name="CapabilityExtract",
            model=get_chat_llm_agno(model=settings.CAPABILITY_MODEL, max_tokens=16000,
                                    reasoning_effort="low"),
            instructions=_extract_instructions(),
        )

    message = f"SOLICITATION: {title}\n\nFILES:\n{source_text}\n\nReturn the JSON."
    return run_structured(build, message, Extraction, label=f"Capability extract {title[:40]}")


# ---- pass 2: research, then score ---------------------------------------------------------
def _year(s: str | None) -> int | None:
    m = re.findall(r"(?:19|20)\d{2}", s or "")
    return int(m[-1]) if m else None


def _recent(contract: dict, category: str | None) -> bool:
    if category == "active_contract":
        return True
    end = _year(contract.get("end_date"))
    return bool(end and end >= date.today().year - _RECENT_YEARS)


def _library(organization_id: str, employee_email: str | None) -> dict[str, dict]:
    """The files that can prove what the company did: everything analysed except solicitations
    and the documents Collecct itself drafted."""
    from client.library_store import get_library_store
    from utils.library_tools import generated_item_ids

    gen = generated_item_ids()
    return {r["item_id"]: r for r in get_library_store().analysed(organization_id, email=employee_email)
            if r.get("item_id") not in gen and r.get("category") not in ("solicitation", "pricing")}


def _score_instructions(company: str) -> str:
    schema = json.dumps(AreaScores.model_json_schema(), separators=(",", ":"))
    rubric = "\n".join(f"  {k}: {v}" for k, v in sorted(RUBRIC.items(), reverse=True))
    return f"""\
You are {company}'s capture manager. Rate how well {company} can do each requirement of one area
of a government solicitation, from what its OWN library shows. Research first, then score.

RESEARCH — this is the job. The library is the company's memory: past proposals, past
performance write-ups, CPARS, capability statements, resumes. Before scoring:
- Read whole (`read_library_file`) every file whose name or summary suggests it covers this
  area's work. Past PROPOSALS count: a proposal in which the company describes doing this work
  (e.g. a HAZMAT proposal describing how its staff keep hazardous-material records on site) is
  the company's own statement of capability, and a proposal or write-up that names the contract
  where it did the work is evidence of that contract.
- Search (`search_library`, `find_past_performance`, `find_resumes`) with several phrasings per
  requirement: the government's words, the everyday name of the work, the systems and roles.
- Think about the work, not the words: "Logistician III supporting depot maintenance supply"
  is logistics and supply-chain support; "budget documentation" is financial management.

SCORE each requirement (by its `index`):
- evidence: the best 1-3 proofs. `source_id` = the library FILE id the quote is in. `quote` =
  5-40 words copied EXACTLY from that file (code checks it, character for character, ignoring
  spacing). `claim` = what the quote shows, in its own words; no number, name or term that is
  not in that file. `kind` = "contract" when the quote shows work done on a specific contract
  (put its number in `contract_number` if the file gives one), "person" for a resume, else
  "document". `match` = "same" when it is the same KIND of work, even for another customer,
  agency or domain (keeping hazardous-material records for the Army is the same work as for the
  Coast Guard; supply and property-book logistics for a division is the same work as supply
  logistics for a product line); "related" only for adjacent work (environmental consulting for
  HAZMAT documentation). A specific system, certification or years of experience the
  requirement names is matched only by that system, certification or experience.
- score, by this rubric (code caps it at what the proven evidence allows):
{rubric}
- rationale: one or two plain sentences: what the company has done and how close it is.
- gap and action, when the score is 1 or 2: what is missing and how to close it (a hire, a
  resume to add, a teaming partner, a question for the contracting officer).

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _research_tools(organization_id: str, employee_email: str | None, files: dict[str, dict],
                    on_call=None) -> list:
    from client.library_store import get_library_store
    from utils.library_tools import library_tools

    store = get_library_store()

    def read_library_file(file_id: str) -> str:
        """The full text of one library file (up to about 60,000 characters)."""
        if file_id not in files:
            return "Not a file you can use. Pick an id from the LIBRARY list."
        if on_call:
            on_call("read", files[file_id].get("name") or file_id, None)
        text = store.source_text(organization_id, file_id) or ""
        return text[:60000] + ("\n…[cut]" if len(text) > 60000 else "")

    return [*library_tools(organization_id, employee_email, on_call=on_call), read_library_file]


def _score_area(area: str, reqs: list[CapRequirement], files: dict[str, dict], company: str,
                organization_id: str, employee_email: str | None, on_call=None) -> AreaScores:
    def build() -> Agent:
        return Agent(
            name="CapabilityResearch",
            model=get_chat_llm_agno(model=settings.CAPABILITY_MODEL, max_tokens=24000,
                                    reasoning_effort=settings.CAPABILITY_EFFORT),
            instructions=_score_instructions(company),
            tools=_research_tools(organization_id, employee_email, files, on_call),
            tool_call_limit=30,
        )

    library = json.dumps([{"id": i, "name": r.get("name"), "category": r.get("category"),
                           "summary": (r.get("summary") or "")[:300]} for i, r in files.items()])
    lines = [f"{i}. {r.text}" + (f" ({r.source_ref})" if r.source_ref else "")
             for i, r in enumerate(reqs, 1)]
    message = (f"AREA: {area}\n\nREQUIREMENTS:\n" + "\n".join(lines) +
               f"\n\nLIBRARY (every file you may use):\n{library}\n\n"
               "Research, then return the JSON.")
    return run_structured(build, message, AreaScores, label=f"Capability research {area[:30]}",
                          max_attempts=2)


# ---- proof --------------------------------------------------------------------------------
def ceiling(evidence: list[Evidence]) -> int:
    """The highest score the PROVEN evidence allows (RUBRIC)."""
    top = 1
    for e in evidence:
        if not e.verified:
            continue
        if e.kind == "contract":
            top = max(top, (5 if e.recent else 4) if e.match == "same" else 3)
        elif e.kind == "document":
            top = max(top, 3 if e.match == "same" else 2)
        else:  # a person shows we have the skill, not that the company did the work
            top = max(top, 2)
    return top


def _prove(e: Evidence, files: dict[str, dict], g: _Grounder) -> None:
    """The quote is in the file it names, and the claim adds nothing the file doesn't say. A
    contract must be named in that file; its recency comes from the library's record of it."""
    row = files.get(e.source_id)
    if not row:
        e.verified = False
        return
    e.name = e.name or row.get("name") or ""
    e.file, e.web_url = row.get("name"), row.get("web_url")
    if row.get("category") == "resume":
        e.kind = "person"
    e.verified = g.proven(e.claim, e.source_id, e.quote, {e.source_id})
    if not e.verified or e.kind != "contract":
        return
    words = g._load(e.source_id)[0]
    number = _norm(e.contract_number)
    if number and number not in _norm(words):
        e.contract_number = None  # a number the file doesn't hold: keep the proof, drop the number
    known = [c for c in row.get("contracts") or []
             if number and _norm(c.get("contract_number")) == number]
    e.recent = bool(known) and _recent(known[0], row.get("category"))
    if not known and not number:
        # Work the file describes without naming the contract: still the company's work, but
        # no record of when, so it can't count as recent.
        e.recent = False


# ---- the whole thing ----------------------------------------------------------------------
def build_matrix(organization_id: str, opp: dict, source_text: str, company: str,
                 employee_email: str | None = None) -> tuple[list[CapArea], list[dict], dict]:
    """(areas, contacts, stats). `employee_email=None` reads the whole library: the automatic run
    after a reading has no person behind it."""
    title = opp.get("title") or "this solicitation"
    found = extract(title, source_text)
    doc = _tokens(source_text)

    areas: list[CapArea] = []
    total = 0
    for a in found.areas:
        reqs = []
        for r in a.requirements:
            if total >= _MAX_REQUIREMENTS or not r.text.strip():
                break
            reqs.append(CapRequirement(id=uuid.uuid4().hex[:10], text=r.text.strip(),
                                       source_ref=r.source_ref, quote=r.quote,
                                       verified=_quoted(r.quote, doc)))
            total += 1
        if reqs:
            areas.append(CapArea(name=a.name.strip() or "Other", requirements=reqs))
    contacts = []
    for c in found.contacts:
        c.verified = _quoted(c.quote, doc) or _quoted(c.name, doc)
        contacts.append(c.model_dump())

    g = _Grounder(organization_id, employee_email, source_text, company)
    files = _library(organization_id, employee_email)

    def one(area: CapArea) -> None:
        try:
            scored = _score_area(area.name, area.requirements, files, company,
                                 organization_id, employee_email)
        except Exception as exc:  # noqa: BLE001 — one area failing leaves the rest
            logger.warning("Capability: scoring %s failed: %s", area.name, exc)
            for r in area.requirements:
                r.rationale = "Couldn't score this area. Rebuild to try again."
                r.gap = r.gap or "Not scored."
            return
        by_index = {s.index: s for s in scored.requirements}
        for i, r in enumerate(area.requirements, 1):
            s = by_index.get(i)
            if s is None:
                r.rationale = "Not scored."
                r.gap = "Not scored. Rebuild to try again."
                continue
            for e in s.evidence:
                _prove(e, files, g)
            r.evidence = s.evidence
            r.model_score = s.score
            r.score = max(1, min(s.score, ceiling(s.evidence)))
            r.rationale = s.rationale
            if r.score <= 2:
                r.gap = s.gap or "No proof in your library for this."
                r.action = s.action
            if r.model_score > r.score:
                r.rationale += f" (Rated {r.model_score}, lowered to {r.score}: the proof found only supports {r.score}.)"

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, areas))

    reqs = [r for a in areas for r in a.requirements]
    stats = {
        "library_files": len(files),
        "requirements": len(reqs),
        "gaps": sum(1 for r in reqs if r.score <= 2),
        "strong": sum(1 for r in reqs if r.score >= 4),
        "average": round(sum(r.score for r in reqs) / len(reqs), 1) if reqs else None,
        "unverified_quotes": sum(1 for r in reqs if not r.verified),
        "evidence_rejected": sum(1 for r in reqs for e in r.evidence if not e.verified),
    }
    logger.info("Capability %s: %s", title[:40], stats)
    return areas, contacts, stats


# ---- gaps a subcontractor covers ----------------------------------------------------------
class _Cover(BaseModel):
    id: str = Field(description="The gap's id, as given")
    partner: str = Field(description="The subcontractor's name, exactly as given")
    why: str = Field(description="One plain sentence: what is written about them that shows it")


class _Covers(BaseModel):
    covered: list[_Cover] = Field(default_factory=list)


# A subcontractor is matched to every requirement the company cannot prove STRONGLY on its own
# (3 or lower), not only to outright gaps: on a bid where the partner was brought in for the
# spacecraft work, that work had scored 3 on the company's general record and so was never
# offered for matching, and the matrix showed the partner covering nothing (2027-01-01).
_PARTNER_UP_TO = 3


def _which(said: str, names: list[str]) -> str | None:
    """The subcontractor a model meant, by its name on this bid. It may write the name as the
    company's own files do ("... LLC") or drop a tag the bid's entry carries ("(TEST)"), so one
    name containing the other counts, as long as exactly one subcontractor fits."""
    key = lambda x: re.sub(r"[^a-z0-9]+", " ", (x or "").lower()).strip()  # noqa: E731
    want = key(said)
    if not want:
        return None
    exact = [n for n in names if key(n) == want]
    if exact:
        return exact[0]
    near = [n for n in names if key(n) and (key(n) in want or want in key(n))]
    return near[0] if len(near) == 1 else None


def partner_cover(matrix: dict | None, team: str, names: list[str]) -> dict[str, dict]:
    """{requirement id: {partner, why}} for the gaps a subcontractor on this bid covers.

    The score is untouched: it says what the COMPANY can prove, and a partner's contract is
    never the company's own proof. This only says who on the team fills the gap, so a matrix of
    23 gaps does not hide that the subcontractor was brought in for exactly those (2027-01-01).
    A name or an id the model made up is dropped."""
    gaps = [(a["name"], r) for a in (matrix or {}).get("areas") or [] for r in a.get("requirements") or []
            if r.get("score", 5) <= _PARTNER_UP_TO]
    if not gaps or not team.strip() or not names:
        return {}
    listing = "\n".join(f"{r['id']} | {area} | {r['text']}" for area, r in gaps)

    def build() -> Agent:
        return Agent(
            name="CapabilityPartners",
            model=get_chat_llm_agno(model=settings.CAPABILITY_MODEL, max_tokens=8000, reasoning_effort="low"),
            instructions=(
                "A company is bidding with subcontractors. Below are the requirements the company cannot prove "
                "strongly on its own (GAPS), and everything known about each subcontractor (TEAM). Go through EVERY gap, "
                "one by one. Mark a gap as covered when what is written about a subcontractor describes that "
                "kind of work, knowledge, tool or experience: a record of propagation analysis covers a "
                "requirement to know propagation; a named tool covers a requirement to use such tools. Name the "
                "ONE subcontractor that fits best and say in one sentence what in its record shows it.\n"                "A requirement about the QUALIFICATIONS OF A ROLE (a degree, years of experience, a clearance, a "
                "certification for a named position) is covered when a subcontractor supplies the people for "
                "that role, by its work on this bid, the company's own note or its files. Mark it, and say in "
                "`why` which part of the qualification its record shows and which part still has to be "
                "confirmed on the resumes.\n"
                "A line in the record saying the company or file is a test or made-up is not your concern: "
                "judge the match as the record is written.\n"
                "Do not mark a gap when only the company's name, size or industry code would suggest it, when "
                "the requirement is about the buying agency's OWN systems, stations or plans and the record "
                "does not mention that agency, or when it is a duty only the prime contractor can hold "
                "(registration, insurance, licenses, reporting duties). Use only what is written under TEAM.\n\n"
                "Reply with ONLY a JSON object matching this schema (no prose, no code fences):\n"
                + json.dumps(_Covers.model_json_schema(), separators=(",", ":"))),
        )

    found = run_structured(build, f"GAPS (id | area | requirement):\n{listing}\n\nTEAM:\n{team}\n\n"
                           f"`partner` must be one of these names, exactly: {'; '.join(names)}\n\nReturn the JSON.",
                           _Covers, label="Capability partners")
    ids = {r["id"] for _, r in gaps}
    out: dict[str, dict] = {}
    for c in found.covered:
        name = _which(c.partner, names)
        if c.id in ids and name and c.why.strip():
            out[c.id] = {"partner": name, "why": c.why.strip()[:300]}
    return out


def matrix_brief(matrix: dict | None, limit: int = 12) -> str:
    """What the writer should lean on and what it must not claim, from a ready matrix."""
    if not matrix or matrix.get("status") != "ready":
        return ""
    reqs = [(a["name"], r) for a in matrix.get("areas") or [] for r in a.get("requirements") or []]
    strong = [f"- {n}: {r['text']} ({r['score']}/5; " +
              ", ".join(e["name"] for e in r.get("evidence") or [] if e.get("verified"))[:120] + ")"
              for n, r in reqs if r.get("score", 0) >= 4][:limit]
    weak = [f"- {n}: {r['text']} — {r.get('gap') or 'no proof'}"
            + (f" (covered by the subcontractor {r['partner']}: present it as {r['partner']}'s work, never the company's)"
               if r.get("partner") else "")
            for n, r in reqs if r.get("score", 5) <= 2][:limit]
    if not strong and not weak:
        return ""
    return ("CAPABILITY MATRIX (proven against the library):\n"
            + ("OUR STRENGTHS — lead with these:\n" + "\n".join(strong) + "\n" if strong else "")
            + ("OUR GAPS — never claim these; write the approach and flag [NEEDS: …]:\n" + "\n".join(weak) if weak else ""))
