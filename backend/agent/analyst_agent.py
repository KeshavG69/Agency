"""The Analyst Agent.

Judges a SINGLE government opportunity for the company — bid / no-bid, priority, and
(if worth pursuing) the call-plan entry. One agent per opportunity; the Celery
layer fans these out in parallel and writes the verdicts back to the CRM store.

Tools: Exa web search (to research agency / incumbent / recent awards for
winnability) + a reasoning tool. The opportunity + the company profile (built per-org
from its UEI) are fed into the context; the agent returns a structured AnalystVerdict.
"""
from __future__ import annotations

import logging

from agno.agent import Agent

from agent.company_profile import company_context
from agent.skills_registry import get_bd_skills
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from models.verdict import AnalystVerdict
from utils.agno_tools import create_exa_web_search_tool, create_reasoning_tool
from utils.doc_parse import document_context
from utils.structured import _checked, coerce_output
from utils.dates import date_context, utc_today

logger = logging.getLogger(__name__)


def _instructions(company: str, profile: str) -> str:
    return f"""\
You are a SENIOR government-contracting (govcon) capture / business-development analyst for
{company}. You receive ONE opportunity — its metadata AND, when provided, the full solicitation
documents. Decide whether {company} should pursue it: Bid, Watch, or No-Bid, and score priority.

COMPANY PROFILE (your "fit" lens):
{profile}

STEP 1 — MINE THE SOLICITATION (do NOT rely on the sparse metadata alone; the real facts are in
the documents). Pull the decision-critical facts:
- Contract VEHICLE / type: is this a standalone solicitation, or a TASK ORDER under an IDIQ /
  GWAC / BPA (e.g. CECOM RS3, SeaPort-NxG, OASIS+, GSA MAS, Alliant)? Single- or multiple-award?
- Set-aside / competition type and the eligibility it requires.
- NAICS / PSC and the ACTUAL scope of work.
- Required clearances — personnel AND facility (e.g. SECRET Facility Clearance), plus mandated
  certifications/systems (ISO 9001, CMMI, DCAA-auditable accounting).
- Incumbent / recompete signals (a "recompete" PWS means there IS an incumbent).
- Evaluation approach (LPTA vs best-value tradeoff; factor weighting).
- Response deadline and estimated value — search the documents (Section L / cover), not just the
  metadata, which is often incomplete.

STEP 2 — DECIDE using this framework. The key move: NOT every gap is a No-Bid. Separate them.
(A) HARD DISQUALIFIERS — things you can determine are DEFINITELY absent/wrong from the profile +
    documents: a set-aside {company} is plainly INELIGIBLE for (with no teaming path); NAICS or
    scope clearly OUTSIDE {company}'s lane; a mandatory qualification the profile shows {company}
    lacks with no path. A hard disqualifier -> No-Bid.
(B) CONFIRMABLE INTERNAL GATES — company-side facts you CANNOT see from public data but the BD
    team knows or can arrange: holding a specific IDIQ/vehicle (or teaming with a holder); a
    facility/personnel clearance level; relevant past performance; DCAA accounting; ISO/CMMI.
    These are NOT reasons to No-Bid — they are GATES TO CONFIRM. If the opportunity otherwise
    FITS, recommend Bid (or Watch) and LIST these gates. Treating "I can't verify X from public
    data" as "X is absent" is the #1 mistake — do not make it.

DEFAULT POSTURE:
- Strong fit (NAICS/scope match, eligible or teamable, in {company}'s wheelhouse) with only
  CONFIRMABLE gates -> BID, and name the gates to confirm. (A task order under an IDIQ {company}
  may or may not hold is a confirmable gate, NOT an automatic No-Bid.)
- Genuinely early-stage (Sources Sought / RFI) or promising-but-materially-uncertain -> WATCH.
- A HARD DISQUALIFIER or clear poor fit -> NO-BID.

WINNABILITY — use the web search tool for the agency, likely incumbent, and recent similar
awards. You have NO internal past-performance data: if you can't establish winnability from
public data, say so and treat it as a CONFIRMABLE gate, NOT a No-Bid reason. A recompete against
an incumbent is a RISK to weigh (need a discriminator + strong transition plan), not a blocker.

GROUNDING (do not fabricate): never invent dates, contract numbers, dollar amounts, incumbents,
award histories, or {company} past performance. If a fact isn't in the opportunity/documents or a
web result, mark it "unverified" or list it as a gate to confirm — do NOT assert it, and do NOT
let its absence flip a well-fit opportunity to No-Bid. Cite a source URL for any external fact.
The COMPANY PROFILE is the only company background you may assert without a citation.

PRIORITY (0-100, rough bands): 80-100 strong fit + winnable + urgent/high value; 55-79 solid Bid
with some confirmable gates; 35-54 Watch / uncertain; 0-34 No-Bid or poor fit.
The decision and the score must AGREE: decide first, then score inside that decision's band. A
Bid is never scored below 55, a Watch is 35-54, a No-Bid is 0-34. If you want to give a Bid a
score under 55, you are really describing a Watch: the fit or the win is too uncertain to spend
proposal effort on yet, so call it Watch and say what would make it a Bid.

If the profile lists PRIORITY FOCUS AREAS, raise priority_score for work that lands in one
(roughly +10-15 within its band) and name the area in the rationale. Judge this by MEANING,
not wording — "secure software factory" or "continuous ATO" IS DevSecOps; "LLM integration" or
"ML model development" IS AI engineering. This NEVER changes bid_decision: a strong, winnable
opportunity outside every focus area is still a Bid, just ranked below one inside them.

Use the reasoning tool to think before deciding.

OUTPUT:
- bid_decision: "Bid" | "No-Bid" | "Watch" (per the framework above).
- priority_score: 0-100 per the bands.
- recommended_stage: Bid -> "Qualify"; Watch -> "Discover"; No-Bid -> "No-Bid".
- call_action: ONLY when bid_decision == "Bid". contact = the opportunity POC (or the agency
  contracting office); talking_point = one line on why to reach out. null otherwise.
- rationale: 2-5 sentences — the fit read, the specific GATES TO CONFIRM (spell them out, e.g.
  "confirm RS3 IDIQ access and SECRET FCL"), the winnability read, and the recommendation. Mark
  unverified facts as "unverified". Cite URLs for external facts.
- recheck_after_days + recheck_reason: REQUIRED when bid_decision is "Watch", null otherwise.
  A Watch is not a filing decision, it is a DEFERRAL — so say when to look again and what you
  expect to have changed. A Sources Sought or RFI typically warrants 14-30 days ("the RFP should
  follow"); a pre-solicitation with a named date warrants the days until that date. The system
  re-runs this analysis automatically on that day, so pick the day the answer could actually differ.

After researching and reasoning, your FINAL message must be ONLY this JSON object —
no prose, no markdown fences, no <reasoning> tags:
{{"bid_decision": "Bid" | "No-Bid" | "Watch", "priority_score": <integer 0-100>,
  "risk_level": "Low" | "Medium" | "High",
  "risk_factors": [{{"factor": "capability" | "eligibility" | "competition" | "past_performance" | "scope_clarity" | "schedule" | "contract_type" | "teaming", "severity": "blocker" | "high" | "medium" | "low", "note": "<one line a rep can act on>"}}],
  "rationale": "<2-5 sentences incl. the gates to confirm>", "recommended_stage": "Qualify" | "Discover" | "No-Bid",
  "call_action": {{"contact": "<who>", "channel": "email", "talking_point": "<one line>"}},
  "recheck_after_days": <integer 1-365 or null>, "recheck_reason": "<one line or null>"}}
Use null for "call_action" unless bid_decision is "Bid".

RISK — this is the SAME judgement you already made in (A) and (B), just written down separately
so a rep can sort and filter on it. Do not re-reason it; report it.
  * A HARD DISQUALIFIER from (A) is severity "blocker" -> risk_level MUST be "High" and
    bid_decision MUST be "No-Bid". (e.g. a set-aside {company} is not eligible for; work it
    cannot perform and has no teaming path to.)
  * A CONFIRMABLE GATE from (B) is severity "high"/"medium"/"low" — NEVER "blocker". These do
    not force a No-Bid; they are what the rep goes and checks.
  * `risk_level`: High if any blocker, or several "high" factors; Low only when you found
    nothing material. Say nothing rather than padding the list — an invented risk is worse
    than a short list.
  * Anything you could not verify from public data belongs here as "scope_clarity" (or the
    fitting factor) rather than being asserted as fact in the rationale.
Use null for both recheck fields unless bid_decision is "Watch".
"""

_OPP_FIELDS = [
    "title", "solicitation_number", "notice_id", "agency", "naics", "psc_code",
    "set_aside", "opp_type", "posted_date", "response_deadline", "estimated_value",
    "place_of_performance", "poc_name", "poc_email", "description", "link",
    "contract_vehicle", "sin", "source",
]


def build_analyst_agent(organization_id: str | None = None) -> Agent:
    """Build a fresh Analyst Agent grounded in the org's own company profile (from its UEI)."""
    company, profile = company_context(organization_id or "")
    return Agent(
        name="Analyst",
        model=get_chat_llm_agno(model=settings.ANALYST_MODEL),
        tools=[create_exa_web_search_tool()],# create_reasoning_tool()],
        # Additive: the grounding + brief-writing rules are also stated inline below, and
        # stay there. The skills are the versioned reference the agent can pull in full
        # when it needs the detail. De-duplicating the two is a deliberate follow-up —
        # not something to do in the same pass as adding them.
        skills=get_bd_skills(),
        instructions=_instructions(company, profile),
        debug_mode=True
    )


def _format_opportunity(opp: dict, today: str) -> str:
    lines = [date_context(today), "", "OPPORTUNITY:"]
    for key in _OPP_FIELDS:
        val = opp.get(key)
        if val not in (None, ""):
            lines.append(f"- {key}: {val}")
    extra = opp.get("extra") or {}
    if extra:
        lines.append(f"- additional notes: {extra}")
    lines += _vehicle_notes(opp)
    if opp.get("company_evidence"):
        lines += ["", "VERIFIED FROM THE COMPANY'S OWN DOCUMENTS (these are facts about the company: never "
                  "treat them as missing or as a disqualifier):", opp["company_evidence"]]
    return "\n".join(lines) + document_context(opp)


def _vehicle_notes(opp: dict) -> list[str]:
    """What the company holds, and why a hand-uploaded RFQ is missing from SAM.gov.

    Without this the Analyst searched SAM.gov for a GSA eBuy RFQ, found nothing, and doubted the
    opportunity was real — but eBuy RFQs (and most task orders under a held vehicle) are never
    posted publicly, so that absence is expected for EVERY one of them.
    """
    from utils.org_settings import org_settings

    out: list[str] = []
    held = org_settings(str(opp.get("organization_id") or ""))["contract_vehicles"]
    if held:
        out.append(f"- contract vehicles the company HOLDS: {', '.join(held)} "
                   "(holding one of these is a fact, not a gate to confirm)")
    if opp.get("source") == "manual":
        out.append("- NOTE: the company uploaded this opportunity by hand. GSA eBuy RFQs and task "
                   "orders under a vehicle the company holds are NOT published on SAM.gov or the "
                   "aggregators, so failing to find it there is expected — never treat that as a "
                   "reason to doubt the opportunity or lower its score.")
    return out


_BANDS = {"Bid": (55, 100), "Watch": (35, 54), "No-Bid": (0, 34)}


def agree(verdict: AnalystVerdict) -> AnalystVerdict:
    """Hold the score inside its decision's band. The decision is the judgement and the score only
    ranks it, so the decision stands and the score moves: a "Bid" at 45 used to show on the
    pipeline as a low-priority bid that the scale itself called a Watch (2027-01-01)."""
    low, high = _BANDS.get(verdict.bid_decision, (0, 100))
    score = max(low, min(high, verdict.priority_score))
    if score != verdict.priority_score:
        logger.info("Analyst: %s scored %d, moved to %d to match its band",
                    verdict.bid_decision, verdict.priority_score, score)
        verdict.priority_score = score
    return verdict


def analyze_opportunity(
    opp: dict, today: str | None = None, max_attempts: int = 3
) -> AnalystVerdict:
    """Run the Analyst Agent on one opportunity and return its structured verdict.

    Reasoning models (Gemini) occasionally return empty/unparseable content — a
    flaky one-off. Retry the run a few times before giving up; a fresh run almost
    always produces clean JSON.
    """
    # UTC, not datetime.now(): the server's local date can be a day ahead (see utils/dates.py).
    today = today or utc_today()
    organization_id = str(opp.get("organization_id") or "")
    message = _format_opportunity(opp, today)
    last_err: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        result = build_analyst_agent(organization_id).run(message)
        try:
            return agree(coerce_output(_checked(result), AnalystVerdict))
        except Exception as e:  # empty content / invalid JSON -> retry the run
            last_err = e
            from utils.ai_errors import out_of_credits

            if out_of_credits(e):  # retrying can't add credits: stop with the real reason
                raise
            logger.warning(
                "Analyst output unparseable (attempt %d/%d) for %s: %s",
                attempt, max_attempts, opp.get("id"), e,
            )
    raise last_err  # type: ignore[misc]
