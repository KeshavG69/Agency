"""Check the Analyst's "blockers" against the company's own documents before a No-Bid stands.

The Analyst judges from the company profile (built from SAM.gov registration) and the web. The
profile can't hold everything: a facility clearance, a certification, a past contract. So a
blocker like "no Top Secret facility clearance" can be plainly false for a company whose own
proposals state the clearance, and the same bid flipped between Bid and No-Bid from run to run.

For each blocker the company could disprove, we search its library and ask Jev (a decision
model) whether the passages show the company already has what the blocker says it lacks. What is
confirmed goes back to the Analyst as verified fact for one more run.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# A blocker about the company itself (not the market or the schedule) is one its files can settle.
_CHECKABLE = {"eligibility", "capability", "past_performance", "teaming"}
_CONFIRMED = 0.8   # Jev's probability that the documents settle the point
_PASSAGES = 6
_CHARS = 9000


def disproved_blockers(organization_id: str, verdict) -> str:  # noqa: ANN001
    """The verified facts that answer the verdict's blockers, as text for the Analyst, or ""."""
    from client.jev import decide
    from client.library_graph import search_passages

    found: list[str] = []
    for rf in verdict.risk_factors or []:
        if rf.severity != "blocker" or rf.factor not in _CHECKABLE:
            continue
        try:
            hits = search_passages(rf.note, organization_id, k=_PASSAGES)
        except Exception:  # noqa: BLE001 — no evidence means the blocker stands
            logger.warning("Blocker check: library search failed", exc_info=True)
            continue
        if not hits:
            continue
        passages = [f"[{h.get('name') or 'document'}] {' '.join((h.get('text') or '').split())}" for h in hits]
        documents = "\n\n".join(passages)[:_CHARS]
        try:
            a = decide(
                {"what_the_analyst_says_the_company_lacks": rf.note, "the_companys_own_documents": documents},
                {"has_it": {
                    "type": "noul",
                    "instructions": "Do the company's own documents show that the company already has or "
                                    "meets what the analyst says it lacks (the same clearance, certification, "
                                    "experience or capability), stated as a current fact about this company?",
                }},
            ).get("has_it") or {}
        except Exception:  # noqa: BLE001
            continue
        if (a.get("noul") or 0) >= _CONFIRMED:
            found.append(f"- The Analyst said: {rf.note}\n  The company's own documents show otherwise:\n"
                         + "\n".join(f"  > {p[:600]}" for p in passages[:3]))
            logger.info("Blocker disproved by the library (p=%.2f): %s", a.get("noul"), rf.note[:120])
    return "\n".join(found)
