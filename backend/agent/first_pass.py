"""First look at a new SAM.gov notice: Jev sorts it, and only a notice with a real chance of a
bid goes on to the Analyst.

The Analyst (an LLM with web search) costs seconds and cents per notice and most daily notices
are plainly not for the company. Jev answers the same question as probabilities for a fraction of
a cent. It cannot write the reasoning, the call or the risks, so it never has the last word on a
notice worth pursuing: anything it gives a bid FIRST_PASS_MIN_BID or more goes to the Analyst.

`first_look` returns a verdict for a notice it sets aside, or None for "ask the Analyst". Every
doubt is None: Jev unreachable, an answer missing, the gate switched off.
"""
from __future__ import annotations

import logging
from typing import Optional

from app.settings import settings
from models.verdict import AnalystVerdict, RiskFactor

logger = logging.getLogger(__name__)

FIRST_PASS = "first_pass"
SAM_GOV = "sam.gov"
# Days until a set-aside "Watch" is looked at again (the Analyst picks its own; Jev cannot).
RECHECK_DAYS = 30
# Characters per token for the first cut. Real notices run about 4; the usage Jev reports back
# is what the limit is held to.
_CHARS_PER_TOKEN = 4


def applies(opp: dict, requested: bool) -> bool:
    """Whether this run starts with the first look. Not when a person asked for the run, not for
    a notice a person uploaded or already decided, and never over a full Analyst verdict."""
    if not settings.FIRST_PASS_ENABLED or requested:
        return False
    if opp.get("source") != SAM_GOV or opp.get("decision_overridden") or opp.get("company_evidence"):
        return False
    return not (opp.get("analyzed_at") and opp.get("analyzed_by") != FIRST_PASS)


def _questions(company: str) -> dict:
    return {
        "decision": {
            "type": "choice",
            "instructions": (
                f"You are a senior government-contracting capture analyst for {company}. Should the "
                "company pursue this opportunity? Judge the WORK the notice asks for, not its industry "
                "code alone. A fact about the company you cannot see (a security clearance, a contract "
                "vehicle, past performance, a certification) is something to confirm later, never a "
                "reason for No-Bid. When the notice has no set-aside (none, not used, full and open), "
                "the company is eligible."),
            "criteria": {
                "Bid": "The work is the kind the company's profile says it does, it is eligible for the "
                       "set-aside or could team, and there is something to answer (a solicitation, or "
                       "open call such as a Commercial Solutions Opening or Broad Agency Announcement for its "
                       "kind of work). Only things to confirm remain.",
                "Watch": "The work IS the company's kind of work and it could be eligible, but the notice "
                         "is early-stage (Sources Sought, RFI, presolicitation, draft) or materially "
                         "uncertain. Never Watch for work outside what the company does.",
                "No-Bid": "The work is clearly outside what the company does (however early the notice "
                          "is); or the set-aside is limited to a category the company's profile does not "
                          "list (for example service-disabled veteran-owned, 8(a), HUBZone) with no "
                          "teaming path; or the notice is already awarded, cancelled or closed.",
            },
        },
        "in_lane": {"type": "noul", "instructions":
                    "Is the actual work in this notice the kind of work the company's profile says it does?"},
        "eligible": {"type": "noul", "instructions":
                     "Is the company eligible to compete as prime under this notice's set-aside or "
                     "competition type, from its profile? With no set-aside, yes. A security clearance, "
                     "contract vehicle or past performance is not part of this question."},
        "early": {"type": "noul", "instructions":
                  "Is this notice early-stage market research with nothing to bid on yet (Sources "
                  "Sought, RFI, presolicitation, draft)?"},
    }


def _documents(opp: dict) -> str:
    from client.notice_text_store import full_text

    own = (opp.get("document_text") or "").strip()
    whole = full_text(str(opp.get("id") or ""), str(opp.get("organization_id") or "")) if opp.get("id") else ""
    return whole if len(whole) > len(own) else own


def _ask(opp: dict) -> tuple[dict, int]:
    """Jev's answers for one notice, and the tokens it read. The documents are cut so the whole
    request stays within FIRST_PASS_MAX_TOKENS; the notice's own fields are never cut."""
    from agent.analyst_agent import _format_opportunity
    from agent.company_profile import company_context
    from client.jev import ask
    from utils.dates import utc_today

    limit = settings.FIRST_PASS_MAX_TOKENS
    company, profile = company_context(str(opp.get("organization_id") or ""))
    header = _format_opportunity({**opp, "document_text": ""}, utc_today())
    docs = _documents(opp)
    questions = _questions(company)
    fixed = len(profile) + len(header) + len(str(questions))
    room = max(0, limit * _CHARS_PER_TOKEN - fixed)

    def send(text: str) -> tuple[dict, int]:
        state = {"company_profile": profile, "opportunity": header}
        if text:
            state["documents"] = text
        answers, usage = ask(state, questions, timeout=120.0)
        return answers, int(usage.get("input_tokens") or 0)

    answers, used = send(docs[:room])
    if used > limit and docs:  # denser text than the estimate: cut to the measured rate, once
        other = fixed // _CHARS_PER_TOKEN  # tokens that are not the documents
        room = int(min(len(docs), room) * max(0, limit - other) / max(1, used - other) * 0.97)
        answers, used = send(docs[:room])
    return answers, used


def _score(decision: str, bid: float) -> int:
    """A place inside the Analyst's own bands (Watch 35–54, No-Bid 0–34), higher with the chance
    of a bid, so set-aside notices still sort sensibly beside judged ones."""
    share = min(1.0, max(0.0, bid) / max(settings.FIRST_PASS_MIN_BID, 1e-9))
    return 35 + round(share * 19) if decision == "Watch" else round(share * 34)


def _verdict(decision: str, bid: float, answers: dict) -> AnalystVerdict:
    def yes(key: str) -> Optional[float]:
        value = (answers.get(key) or {}).get("noul")
        return float(value) if isinstance(value, (int, float)) else None

    lane, eligible, early = yes("in_lane"), yes("eligible"), yes("early")
    why, risks = [], []
    if lane is not None and lane < 0.5:
        why.append("The work does not look like the kind of work the company does.")
        risks.append(RiskFactor(factor="capability", severity="high",
                                note="The work looks outside what the company's profile covers."))
    if eligible is not None and eligible < 0.5:
        why.append("The company does not look eligible for this notice's set-aside.")
        risks.append(RiskFactor(factor="eligibility", severity="high",
                                note="The set-aside looks closed to the company. Check before ruling it out."))
    if early is not None and early > 0.5:
        why.append("It is early-stage, with nothing to bid on yet.")
    if not why:
        why.append("Nothing in it points to a bid the company could win.")
    rationale = (f"First look only, not the full analysis. Chance of a bid: about {round(bid * 100)}%. "
                 + " ".join(why) + " Ask for the full analysis to see the Analyst's reasoning.")
    watch = decision == "Watch"
    return AnalystVerdict(
        bid_decision=decision,
        risk_level="Medium" if watch else "High",
        risk_factors=risks,
        priority_score=_score(decision, bid),
        rationale=rationale,
        recommended_stage="Discover" if watch else "No-Bid",
        recheck_after_days=RECHECK_DAYS if watch else None,
        recheck_reason="First look only: look again in case a solicitation has followed." if watch else None,
    )


def first_look(opp: dict) -> Optional[AnalystVerdict]:
    """A verdict for a notice the first look sets aside; None = send it to the Analyst."""
    try:
        answers, used = _ask(opp)
        decision = answers.get("decision") or {}
        chances = decision.get("probabilities") or {}
        choice, bid = decision.get("choice"), chances.get("Bid")
        if choice not in ("Bid", "Watch", "No-Bid") or not isinstance(bid, (int, float)):
            return None
        if choice == "Bid" or bid >= settings.FIRST_PASS_MIN_BID:
            logger.info("First look %s: to the Analyst (%s, bid %.2f, %d tokens)",
                        opp.get("id"), choice, bid, used)
            return None
        logger.info("First look %s: set aside as %s (bid %.2f, %d tokens)", opp.get("id"), choice, bid, used)
        return _verdict(choice, float(bid), answers)
    except Exception as exc:  # noqa: BLE001 — any doubt goes to the Analyst
        logger.warning("First look failed for %s, asking the Analyst: %s", opp.get("id"), exc)
        return None
