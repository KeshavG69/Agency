"""Scoring contracts that are about to end against the company's own past awards.

The method is the public "Claude Bid Calendar" one, step for step:

    1. keep contracts whose current end date is in the next 24 months, at the agencies the
       company sells to, in its NAICS codes
    2. the company's own past awards (USAspending, by UEI) are the fit profile
    3. score each contract 1 to 5 against that profile, with one sentence on why
    4. an office with two or more signals (a contract ending AND an open sources sought,
       special notice or presolicitation) is a likely recompete and goes first

Code does the parts that are arithmetic (the window, the size range, which office, whether a
notice is open). The model does the one part that is a judgement: is this the same kind of work.
It scores a shortlist only, because a single agency has thousands of contracts ending.
"""
from __future__ import annotations

import logging
from collections import Counter

from agno.agent import Agent
from pydantic import BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

MIN_VALUE = 250_000          # below this a recompete is rarely worth a pursuit
DEFAULT_MAX = 5_000_000      # a company with no past awards on record
STRETCH = 2                  # "size is a stretch": up to twice the largest contract it has held
MAX_AGENCIES = 6
SHORTLIST = 120              # contracts that get their office looked up and a written reason
BATCH = 20
TRIAGE_BATCH = 40            # contracts per first-pass read (one line each)
TRIAGE_MAX = 3000            # the most contracts the first pass reads in one scan
EARLY_NOTICES = {"sources sought", "special notice", "presolicitation"}

GUIDE = """\
5 = same office or same kind of work as one of our past awards, we qualify, size fits
4 = similar work at a different office, we qualify, size fits
3 = related work, or size is a stretch
2 = we qualify, but no related past work
1 = a set-aside, clearance or size limit we don't meet"""


# ---- the arithmetic ---------------------------------------------------------------------
def size_range(past: list[dict], settings_: dict | None = None) -> dict:
    """The contract sizes the company can credibly prime: what an admin set, else from its
    own record (the floor, up to the largest contract it has held)."""
    s = settings_ or {}
    biggest = max((a.get("obligated") or 0 for a in past), default=0)
    return {
        "min": float(s.get("min_value") or MIN_VALUE),
        "max": float(s.get("max_value") or biggest or DEFAULT_MAX),
        "from_past_awards": not s.get("max_value") and bool(biggest),
    }


def target_agencies(past: list[dict], settings_: dict | None = None) -> list[str]:
    """The agencies to watch: what an admin set, else the ones that already buy from the company."""
    chosen = [a.strip() for a in ((settings_ or {}).get("agencies") or []) if a and a.strip()]
    if chosen:
        return chosen
    counts = Counter(a["sub_agency"] for a in past if a.get("sub_agency"))
    return [name for name, _ in counts.most_common(MAX_AGENCIES)]


def is_ours(row: dict, uei: str | None) -> bool:
    return bool(uei) and (row.get("recipient_uei") or "").upper() == uei.upper()


def pre_rank(row: dict, past: list[dict]) -> int:
    """How close a contract's codes are to work the company has won. Orders the shortlist only;
    it is not the fit score."""
    naics = {a.get("naics") for a in past if a.get("naics")}
    psc = {a.get("psc") for a in past if a.get("psc")}
    family = {p[:2] for p in psc}
    p = row.get("psc") or ""
    return (3 if p in psc else 1 if p[:2] in family else 0) + (2 if row.get("naics") in naics else 0)


def candidates(rows: list[dict], past: list[dict], size: dict, limit: int = TRIAGE_MAX) -> list[dict]:
    """The contracts the first pass reads: the right size, and coded like work the company has won.

    Same service code AND same NAICS as a past award comes first. If that leaves too few to fill
    a shortlist, the next-closest codes are added.
    """
    sized = [r for r in rows if size_fit(r, size) != "too large"]
    ranked = sorted(sized, key=lambda r: (-pre_rank(r, past), size_fit(r, size) != "fits",
                                          -(r.get("obligated") or 0)))
    close = [r for r in ranked if pre_rank(r, past) >= 5]
    return (close if len(close) >= SHORTLIST else ranked)[:limit]


def shortlist(rows: list[dict], size: dict, limit: int = SHORTLIST) -> list[dict]:
    """The contracts worth a closer look: the first pass's best, the right size before a stretch."""
    ranked = sorted(rows, key=lambda r: (-(r.get("triage") or 0), size_fit(r, size) != "fits",
                                         -(r.get("obligated") or 0)))
    return ranked[:limit]


def office_signals(office: str | None, notices: list[dict], today: str) -> list[dict]:
    """Open early notices from the same contracting office.

    SAM.gov writes an agency as a path ("DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG") and
    USAspending names the office alone ("W6QK ACC-APG"), so the office is matched as the last
    part of the path.
    """
    name = (office or "").strip().lower()
    if not name:
        return []
    found = []
    for n in notices:
        if (n.get("opp_type") or "").strip().lower() not in EARLY_NOTICES:
            continue
        deadline = n.get("response_deadline")
        if deadline and str(deadline)[:10] < today:
            continue
        parts = [p.strip().lower() for p in (n.get("agency") or "").split("›")]
        if name in parts:
            found.append({"id": str(n.get("_id") or n.get("id") or ""), "title": n.get("title"),
                          "type": n.get("opp_type"), "notice_id": n.get("notice_id"),
                          "response_deadline": str(deadline)[:10] if deadline else None})
    return found


def size_fit(row: dict, size: dict) -> str:
    v = row.get("obligated")
    if v is None:
        return "unknown"
    if v <= size["max"]:
        return "fits"
    return "stretch" if v <= size["max"] * STRETCH else "too large"


# ---- the judgement ----------------------------------------------------------------------
class Kind(BaseModel):
    n: int
    s: int = Field(ge=1, le=5)


class Kinds(BaseModel):
    scores: list[Kind]


def _triage_instructions(company: str, profile: str) -> str:
    return f"""\
You are the bid analyst for {company}. You get a long list of contracts held by other companies,
one line each, and {company}'s own past awards. For each contract, say how close the WORK is to
work {company} has done, from 1 to 5:

5 = the same kind of work as one of the past awards
4 = similar work
3 = related work
2 = work {company} could plausibly do, but nothing like it in the past awards
1 = different work (a product, a trade or a service {company} does not provide)

{profile}

Judge the description, not the codes: every contract here already shares a NAICS code with
{company}. A vague or empty description cannot score above 3.
Return one entry per contract number. JSON only: {{"scores": [{{"n": 1, "s": 4}}]}}"""


def triage_batch(organization_id: str, rows: list[dict], past: list[dict]) -> dict[int, int]:
    """First pass: how close each contract's work is to the company's, by 1-based position."""
    from agent.company_profile import company_context

    company, profile = company_context(organization_id)
    lines = "\n".join(
        f"{i + 1}. {(r.get('description') or 'no description')[:200]} | NAICS {r.get('naics') or '?'}"
        f" PSC {r.get('psc') or '?'} | ${float(r.get('obligated') or 0):,.0f}"
        for i, r in enumerate(rows))
    out = run_structured(
        lambda: Agent(name="UpcomingTriage",
                      model=get_chat_llm_agno(model=settings.UPCOMING_MODEL, max_tokens=4000,
                                              reasoning_effort="low", timeout=180),
                      instructions=_triage_instructions(company, profile)),
        f"OUR PAST AWARDS:\n{_past_block(past, 30)}\n\nCONTRACTS:\n{lines}\n\nReturn the JSON.",
        Kinds, label=f"Upcoming triage {organization_id}", max_attempts=2)
    return {k.n: k.s for k in out.scores if 1 <= k.n <= len(rows)}


class Fit(BaseModel):
    n: int = Field(description="The contract's number from the list")
    score: int = Field(ge=1, le=5)
    why: str = Field(description="One sentence. Name the past award ID or the fact it rests on.")
    missing: str | None = Field(default=None, description="A fact you needed and did not have, or null")


class Fits(BaseModel):
    scores: list[Fit]


def _instructions(company: str, profile: str) -> str:
    return f"""\
You are the bid analyst for {company}. You are given contracts held by OTHER companies that are
about to end, and {company}'s own past awards. Score each contract for fit from 1 to 5.

{profile}

SCORING GUIDE (use exactly this):
{GUIDE}

How to read it:
- "Same office" is decided for you: each contract says whether its office matches a past award.
- "Same kind of work" is your call: compare the contract's description, NAICS and PSC with the
  descriptions of the past awards. Two contracts sharing only a broad NAICS code are not the
  same kind of work.
- "Size fits" is decided for you: each contract says fits, stretch or too large.
- "We qualify": a contract with no set-aside is open to everyone. For a set-aside, check the
  company profile's socioeconomic list. If you cannot tell, do not assume either way: score the
  work and say in `missing` which eligibility needs checking.
  A self-certified small disadvantaged business is NOT 8(a) certified, and "small" depends on
  the NAICS size standard: do not write that the company is eligible unless the list says so.
- Score 1 only for a limit the profile shows {company} does not meet, or a contract marked too large.

Rules:
- One sentence of reason per contract. Cite the past award ID you compared it with.
- Never invent a value, date, incumbent, office or past award. Use only what is given.
- If a detail is missing, say what is missing instead of guessing.
- Return one entry for every contract number you were given.
Return JSON: {{"scores": [{{"n": 1, "score": 4, "why": "...", "missing": null}}]}}"""


def _past_block(past: list[dict], limit: int = 40) -> str:
    lines = []
    for a in past[:limit]:
        lines.append(
            f"- {a.get('award_id')} | {a.get('office') or a.get('sub_agency') or 'office not on record'}"
            f" | NAICS {a.get('naics') or '?'} PSC {a.get('psc') or '?'}"
            f" | ${float(a.get('obligated') or 0):,.0f} | {(a.get('description') or 'no description')[:220]}")
    return "\n".join(lines) or "(no past awards on record)"


def _contract_block(n: int, r: dict) -> str:
    return (
        f"{n}. {r.get('award_id')} | office: {r.get('office') or 'not on record'} ({r.get('sub_agency')})"
        f" | same office as a past award: {'yes' if r.get('same_office') else 'no'}"
        f" | held by {r.get('recipient')} | ${float(r.get('obligated') or 0):,.0f} paid, size {r.get('size_fit')}"
        f" | ends {r.get('end_date')} | NAICS {r.get('naics') or '?'} PSC {r.get('psc') or '?'}"
        f" | set-aside: {r.get('set_aside') or 'none on record'}"
        f" | {(r.get('description') or 'no description')[:300]}")


def score_batch(organization_id: str, rows: list[dict], past: list[dict]) -> dict[int, Fit]:
    """Fit scores for up to BATCH contracts, by their position in `rows` (1-based)."""
    from agent.company_profile import company_context

    company, profile = company_context(organization_id)
    message = (f"OUR PAST AWARDS:\n{_past_block(past)}\n\nCONTRACTS ENDING:\n"
               + "\n".join(_contract_block(i + 1, r) for i, r in enumerate(rows))
               + "\n\nReturn the JSON.")
    out = run_structured(
        lambda: Agent(name="UpcomingFit",
                      model=get_chat_llm_agno(model=settings.UPCOMING_MODEL, max_tokens=8000,
                                              reasoning_effort="low", timeout=240),
                      instructions=_instructions(company, profile)),
        message, Fits, label=f"Upcoming fit {organization_id}", max_attempts=2)
    return {f.n: f for f in out.scores if 1 <= f.n <= len(rows)}


def apply_scores(rows: list[dict], scores: dict[int, Fit]) -> None:
    """Write the model's scores onto the rows, with the two limits code can see enforced."""
    for i, r in enumerate(rows, start=1):
        f = scores.get(i)
        if not f:
            r.update(score=None, why="Not scored yet.", missing=None)
            continue
        score = f.score
        if r.get("size_fit") == "too large":
            score = 1
        elif r.get("size_fit") == "stretch":
            score = min(score, 3)
        r.update(score=score, why=f.why.strip(), missing=(f.missing or "").strip() or None)
