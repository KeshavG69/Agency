"""Today follows the bid's own steps: decide, read, write, review, price, send."""
from datetime import date

import app.worker  # noqa: F401  (the planner module registers its tasks on import)
from tasks import action_plan_tasks as t

TODAY = date(2026, 12, 26)
WRITE = {"production": "write"}
WRITTEN = {"production": "write", "gen_status": "written"}
PRICE = {"production": "price"}
PRICED = {"production": "price", "pricing": {"status": "priced"}}


def _pkg(could_disqualify=0, not_written=(), status="ready"):
    return {"status": status, "not_written": list(not_written),
            "grades": [{"summary": {"could_disqualify": could_disqualify}}]}


def _step(opp, **ctx):
    step = t.next_step(opp, {"items": [], "package": None, **ctx}, set())
    return step.kind if step else None


def test_a_recommended_bid_waits_for_a_go_ahead_until_someone_starts_on_it():
    bid = {"bid_decision": "Bid"}
    assert _step(bid) == "approve_capture"
    assert _step({**bid, "capture_approved": True}) == "read_solicitation"
    assert _step(bid, items=[WRITE]) == "write_documents"       # the checklist is the go-ahead


def test_a_bid_a_person_added_skips_the_decision_whatever_the_analyst_said():
    mine = {"added_by": "a@b.co", "bid_decision": "Watch", "priority_score": 90}
    assert _step(mine) == "read_solicitation"
    assert not t._is_terminal({**mine, "bid_decision": "No-Bid"}, TODAY)
    assert t._is_terminal({"bid_decision": "No-Bid"}, TODAY)
    assert t._is_terminal({**mine, "stage": "Submitted"}, TODAY)


def test_the_proposal_steps_come_in_the_bid_pages_order():
    bid = {"added_by": "a@b.co", "bid_decision": "Bid"}
    assert _step(bid, items=[WRITE, PRICE]) == "write_documents"
    assert _step(bid, items=[WRITE, PRICE], package={"status": "building"}) is None   # busy, no card
    assert _step(bid, items=[WRITTEN, PRICE], package=_pkg(could_disqualify=2)) == "fix_review"
    assert _step(bid, items=[WRITTEN, PRICE], package=_pkg(not_written=["FAR 52.209-7"])) == "fix_review"
    assert _step(bid, items=[WRITTEN, PRICE], package=_pkg()) == "price_bid"
    assert _step(bid, items=[WRITTEN, {"production": "price", "pricing": {"status": "pricing"}}],
                 package=_pkg()) == "submit"                    # pricing is running: nothing to press
    assert _step(bid, items=[WRITTEN, PRICED], package=_pkg()) == "submit"
    assert _step(bid, items=[WRITTEN], package=_pkg()) == "submit"   # a bid that asks for no price
    assert _step({**bid, "stage": "Submitted"}, items=[WRITTEN, PRICED], package=_pkg()) is None


def test_a_step_ticked_off_by_hand_moves_the_bid_on():
    bid = {"added_by": "a@b.co"}
    ctx = {"items": [WRITTEN, PRICE], "package": _pkg(could_disqualify=1)}
    assert t.next_step(bid, ctx, {"fix_review"}).kind == "price_bid"


def test_a_call_is_beside_the_steps_not_one_of_them():
    assert "call" not in t.CHAIN_KINDS and "review_docs" not in t.CHAIN_KINDS
    assert t.SIDE_KINDS == ("call", "review_docs")
    assert {s.kind for s in t.STEPS}.isdisjoint(t.SIDE_KINDS)


def test_an_old_notice_with_no_response_date_stops_asking():
    old = {"bid_decision": "Watch", "priority_score": 80, "posted_date": "2026-07-01"}
    assert t._stale_undated(old, {"items": []}, TODAY)
    assert not t._stale_undated({**old, "posted_date": "2026-12-01"}, {"items": []}, TODAY)
    assert not t._stale_undated({**old, "response_deadline": "2027-01-10"}, {"items": []}, TODAY)
    assert not t._stale_undated({**old, "added_by": "a@b.co"}, {"items": []}, TODAY)   # committed
    assert not t._stale_undated({"bid_decision": "Watch"}, {"items": []}, TODAY)       # no posted date


def test_the_fix_card_says_what_is_wrong():
    reason = t._fix_reason({}, {"package": _pkg(could_disqualify=1, not_written=["A", "B"])})
    assert reason == ("1 thing in the drafts could get this offer rejected; "
                      "2 documents were not written. Fix this before sending.")
