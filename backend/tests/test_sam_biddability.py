"""A pasted SAM.gov link to something that can't be bid on is refused, with the reason."""
import pytest

from utils.sam_gov import _biddability


def _raw(kind="o", due="2099-01-01T17:00:00-05:00", **flags):
    return {"data2": {"type": kind, "title": "X", "solicitation": {"deadlines": {"response": due}},
                      "award": {"awardee": {"name": "COACTINT LLC"}, "amount": "1250000", "date": "2026-12-11"}},
            **flags}


@pytest.mark.parametrize("raw, words", [
    (_raw("a"), "award to COACTINT LLC ($1,250,000, 2026-12-11)"),
    (_raw("u"), "justification"),
    (_raw("g"), "sale of government property"),
    (_raw(cancelled=True), "cancelled"),
    (_raw(deleted=True), "removed"),
    (_raw(archived=True), "archived"),
])
def test_not_biddable_notices_are_refused(raw, words):
    blocked, warning = _biddability(raw)
    assert blocked and words in blocked and warning is None


def test_a_past_deadline_is_imported_with_a_warning():
    blocked, warning = _biddability(_raw(due="2020-01-01T17:00:00-05:00"))
    assert blocked is None and "2020-01-01" in warning


def test_a_special_notice_is_imported_with_a_note():
    blocked, warning = _biddability(_raw("s"))
    assert blocked is None and "special notice" in warning


@pytest.mark.parametrize("kind", ["o", "k", "p", "r"])
def test_open_bids_and_early_notices_import_cleanly(kind):
    assert _biddability(_raw(kind)) == (None, None)
