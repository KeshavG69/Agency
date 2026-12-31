"""The pipeline's five groups: one group per opportunity, the same in Python and in the database."""
import re

from utils.pipeline_groups import GROUPS, group_clause, group_of


def _holds(doc: dict, clause: dict) -> bool:
    """The few database operators the clauses use, run here on a plain dict."""
    for key, want in clause.items():
        if key == "$and":
            ok = all(_holds(doc, c) for c in want)
        elif key == "$or":
            ok = any(_holds(doc, c) for c in want)
        elif key == "$nor":
            ok = not any(_holds(doc, c) for c in want)
        elif not isinstance(want, dict):
            ok = doc.get(key) == want
        elif "$gte" in want:
            ok = isinstance(doc.get(key), str) and doc[key] >= want["$gte"]
        else:
            assert set(want) == {"$regex", "$options"} and want["$options"] == "i"
            value = doc.get(key)
            ok = isinstance(value, str) and re.search(want["$regex"], value, re.I) is not None
        if not ok:
            return False
    return True


TODAY = "2026-12-31"

CASES = [
    ({"title": "Network operations support", "opp_type": "Solicitation"}, "live_bids"),
    ({"title": "Help desk", "opp_type": "Combined Synopsis/Solicitation"}, "live_bids"),
    ({"title": "GSA eBuy RFQ for cloud hosting", "source": "manual"}, "live_bids"),
    ({"title": "Pasted in", "added_by": "u1", "opp_type": None}, "live_bids"),
    ({"title": "Cyber range services", "opp_type": "Sources Sought"}, "live_rfis"),
    ({"title": "RFI: zero trust tools", "opp_type": "Special Notice"}, "live_rfis"),
    ({"title": "Request for Information - data platform", "opp_type": "Solicitation"}, "live_rfis"),
    ({"title": "AFWERX SBIR Phase II open topic", "opp_type": "Solicitation"}, "cso_ota_sbir"),
    ({"title": "Commercial Solutions Opening (CSO) for autonomy", "opp_type": "Sources Sought"}, "cso_ota_sbir"),
    ({"title": "Prototype Other Transaction for sensors", "opp_type": "Special Notice"}, "cso_ota_sbir"),
    ({"title": "IT services IDIQ recompete", "opp_type": "Presolicitation"}, "idiq"),
    ({"title": "Task Order 14 - sustainment", "opp_type": "Solicitation"}, "idiq"),
    ({"title": "Help desk quote", "contract_vehicle": "GSA MAS", "source": "manual"}, "idiq"),
    ({"title": "Radar upgrade", "opp_type": "Presolicitation"}, "future"),
    ({"title": "Award of contract", "opp_type": "Award Notice"}, "future"),
    ({"title": "Justification", "opp_type": "Justification"}, "future"),
    ({"title": "No type at all"}, "future"),
    ({}, "future"),
    # A live bid past its deadline is in no group; one due today, or with no date, still is.
    ({"title": "Old solicitation", "opp_type": "Solicitation", "response_deadline": "2026-12-30"}, None),
    ({"title": "Due today", "opp_type": "Solicitation", "response_deadline": "2026-12-31"}, "live_bids"),
    ({"title": "No date", "opp_type": "Solicitation", "response_deadline": ""}, "live_bids"),
    # Only live bids close this way: an old RFI or IDIQ notice stays where it was.
    ({"title": "Old RFI", "opp_type": "Sources Sought", "response_deadline": "2026-01-01"}, "live_rfis"),
    # Whole words only.
    ({"title": "Rotary wing machine parts", "opp_type": "Solicitation"}, "live_bids"),
    ({"title": "Quota management software", "opp_type": "Presolicitation"}, "future"),
]


def test_each_opportunity_is_in_the_group_a_person_would_put_it_in():
    for opp, want in CASES:
        assert group_of(opp, TODAY) == want, opp


def test_the_database_filter_agrees_and_puts_each_in_exactly_one_group():
    for opp, want in CASES:
        hits = [g for g in GROUPS if _holds(opp, group_clause(g, TODAY))]
        assert hits == ([want] if want else []), (opp, hits)


def test_an_unknown_group_filters_nothing():
    assert group_clause(None) is None and group_clause("all") is None and group_clause("nope") is None
