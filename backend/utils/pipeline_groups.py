"""The pipeline's five groups, the way a capture team sorts its work:

  live_bids     something to answer now: a solicitation, or a request a person brought in
  live_rfis     the government asking questions: sources sought, RFIs, market research
  cso_ota_sbir  the non-traditional routes: CSOs, OTAs, SBIR and STTR
  idiq          work under a vehicle: IDIQs, task orders, BPAs, GWACs
  future        everything not open yet or not answerable: presolicitations and other notices

Every opportunity is in at most one group. A live bid whose response deadline has passed is in
none: there is nothing left to answer, so it shows only under "All". The rules are checked in the order below and the first
that fits wins, so an SBIR sources-sought is "cso_ota_sbir", not an RFI. Nothing is stored on the
opportunity: the group is worked out from its notice type and title each time, both here in
Python (`group_of`) and as a database filter (`group_clause`), from the one table of rules, so the
list, the counts and a single record can never disagree. No model is asked.
"""
from __future__ import annotations

import re
from datetime import date

GROUPS = ("live_bids", "live_rfis", "cso_ota_sbir", "idiq", "future")
LABELS = {"live_bids": "Live bids", "live_rfis": "Live RFIs", "cso_ota_sbir": "CSO / OTA / SBIR",
          "idiq": "IDIQ", "future": "Future"}

# (group, [(field, pattern)]): the group fits when any pattern is found in its field, any case.
# `\b` keeps "OTA" from matching "rotary" and "MAC" from matching "machine".
_RULES: list[tuple[str, list[tuple[str, str]]]] = [
    ("cso_ota_sbir", [("title", r"\b(CSO|commercial solutions opening|OTA|OTAs|other transaction|SBIR|STTR)\b")]),
    ("idiq", [("title", r"\b(IDIQ|indefinite[- ]delivery|MATOC|SATOC|GWAC|BPA|blanket purchase|task order|"
                        r"delivery order|fair opportunity|on-?ramp)\b"),
              ("contract_vehicle", r"\S")]),
    ("live_rfis", [("opp_type", r"sources sought|request for information|special notice"),
                   ("title", r"\b(RFI|request for information|sources sought|market research|industry day)\b")]),
    ("live_bids", [("opp_type", r"^\s*(solicitation|combined synopsis)"),
                   # A request a person uploaded or pasted in is one they mean to answer.
                   ("source", r"^manual$"), ("added_by", r"\S")]),
]


def _fits(opp: dict, conditions: list[tuple[str, str]]) -> bool:
    return any(re.search(p, str(opp.get(f) or ""), re.I) for f, p in conditions)


def _closed(opp: dict, today: str) -> bool:
    """Its response deadline is behind us. Deadlines are 'YYYY-MM-DD', so text order is date order;
    a bid with no deadline is still open."""
    due = opp.get("response_deadline")
    return isinstance(due, str) and due != "" and due < today


def _still_open(today: str) -> dict:
    return {"$or": [{"response_deadline": None}, {"response_deadline": ""},
                    {"response_deadline": {"$gte": today}}]}


def group_of(opp: dict, today: str | None = None) -> str | None:
    """The opportunity's group, or None for a live bid past its deadline."""
    for group, conditions in _RULES:
        if _fits(opp, conditions):
            if group == "live_bids" and _closed(opp, today or date.today().isoformat()):
                return None
            return group
    return "future"


def _any(conditions: list[tuple[str, str]]) -> dict:
    return {"$or": [{f: {"$regex": p, "$options": "i"}} for f, p in conditions]}


def group_clause(group: str | None, today: str | None = None) -> dict | None:
    """The database filter for one group; None for no group or one that does not exist."""
    if group not in GROUPS:
        return None
    earlier = []
    for name, conditions in _RULES:
        if name == group:
            parts = [_any(conditions), *([{"$nor": earlier}] if earlier else [])]
            if name == "live_bids":
                parts.append(_still_open(today or date.today().isoformat()))
            return parts[0] if len(parts) == 1 else {"$and": parts}
        earlier.append(_any(conditions))
    return {"$nor": earlier}  # future: none of the rules fit
