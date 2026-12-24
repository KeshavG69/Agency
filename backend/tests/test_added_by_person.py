"""A bid a person added themselves (pasted link or upload) is already their go-ahead: Today
never asks them to approve capture on it. A bid the daily scan found still needs the approval."""
from tasks.action_plan_tasks import STEPS, added_by_person


def _approve():
    return next(s for s in STEPS if s.kind == "approve_capture")


def test_scan_found_bid_still_needs_approval():
    assert _approve().pending({"bid_decision": "Bid", "source": "sam.gov"}, {})


def test_person_added_bid_needs_no_approval():
    step = _approve()
    assert not step.pending({"bid_decision": "Bid", "source": "sam.gov", "added_by": "a@b.co"}, {})
    assert not step.pending({"bid_decision": "Bid", "source": "manual"}, {})
    assert added_by_person({"added_by": "a@b.co"}) and not added_by_person({"source": "sam.gov"})
