"""Upcoming bids: the arithmetic around the fit score (the window, size, office, signals)."""
from datetime import date

from agent import upcoming_agent as fit
from utils import usaspending

PAST = [
    {"award_id": "W1", "sub_agency": "Department of the Army", "office": "W6QK ACC-APG",
     "naics": "541715", "psc": "AC13", "obligated": 60_000_000},
    {"award_id": "N1", "sub_agency": "Department of the Navy", "office": "NSWC DAHLGREN",
     "naics": "541512", "psc": "DA01", "obligated": 5_000_000},
    {"award_id": "W2", "sub_agency": "Department of the Army", "naics": "541715", "psc": "AC13",
     "obligated": 1_000_000},
]


def test_fiscal_year_window_counts_the_current_year():
    # 26 Dec 2026 is in fiscal 2027, so five fiscal years back starts on 1 Oct 2022.
    assert usaspending.fiscal_years_back(5, date(2026, 12, 26)) == "2022-10-01"
    assert usaspending.fiscal_years_back(5, date(2026, 9, 30)) == "2021-10-01"


def test_agencies_and_size_come_from_past_awards_unless_set():
    assert fit.target_agencies(PAST) == ["Department of the Army", "Department of the Navy"]
    assert fit.target_agencies(PAST, {"agencies": [" Missile Defense Agency ", ""]}) == ["Missile Defense Agency"]
    size = fit.size_range(PAST)
    assert (size["min"], size["max"], size["from_past_awards"]) == (250_000, 60_000_000, True)
    assert fit.size_range(PAST, {"max_value": 10_000_000})["max"] == 10_000_000
    assert fit.size_range([])["max"] == fit.DEFAULT_MAX


def test_size_fit_marks_a_stretch_and_too_large():
    size = fit.size_range(PAST)
    assert fit.size_fit({"obligated": 59_000_000}, size) == "fits"
    assert fit.size_fit({"obligated": 100_000_000}, size) == "stretch"
    assert fit.size_fit({"obligated": 130_000_000}, size) == "too large"
    assert fit.size_fit({}, size) == "unknown"


def test_our_own_contract_is_recognised_by_uei():
    assert fit.is_ours({"recipient_uei": "abc123"}, "ABC123")
    assert not fit.is_ours({"recipient_uei": "OTHER"}, "ABC123")
    assert not fit.is_ours({"recipient_uei": None}, None)


def test_candidates_prefer_codes_the_company_has_won():
    size = fit.size_range(PAST)
    rows = [{"key": f"same{i}", "naics": "541715", "psc": "AC13", "obligated": 1_000_000 + i}
            for i in range(fit.SHORTLIST)]
    rows += [{"key": "other", "naics": "236220", "psc": "Z1AA", "obligated": 2_000_000},
             {"key": "huge", "naics": "541715", "psc": "AC13", "obligated": 500_000_000}]
    got = {r["key"] for r in fit.candidates(rows, PAST, size)}
    assert "other" not in got and "huge" not in got and len(got) == fit.SHORTLIST
    # too few close matches: the next-closest codes fill in, but never one that is too large
    few = fit.candidates(rows[:3] + rows[-2:], PAST, size)
    assert [r["key"] for r in few][-1] == "other" and "huge" not in {r["key"] for r in few}


def test_shortlist_takes_the_best_first_pass_and_the_right_size_first():
    size = fit.size_range(PAST)
    rows = [{"key": "a", "triage": 5, "obligated": 100_000_000},   # a stretch
            {"key": "b", "triage": 5, "obligated": 2_000_000},
            {"key": "c", "triage": 3, "obligated": 50_000_000},
            {"key": "d", "triage": None, "obligated": 9_000_000}]
    assert [r["key"] for r in fit.shortlist(rows, size, limit=3)] == ["b", "a", "c"]


def test_office_signal_matches_the_last_part_of_the_sam_path():
    notices = [
        {"_id": 1, "title": "RFI", "opp_type": "Sources Sought", "response_deadline": "2027-02-01",
         "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG"},
        {"_id": 2, "title": "Closed", "opp_type": "Sources Sought", "response_deadline": "2026-01-01",
         "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG"},
        {"_id": 3, "title": "An RFP", "opp_type": "Solicitation",
         "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG"},
        {"_id": 4, "title": "Elsewhere", "opp_type": "Presolicitation",
         "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG NATICK"},
    ]
    got = fit.office_signals("W6QK ACC-APG", notices, "2026-12-26")
    assert [s["id"] for s in got] == ["1"]
    assert fit.office_signals(None, notices, "2026-12-26") == []


def test_scores_respect_the_size_limit_and_missing_rows_say_so():
    rows = [{"size_fit": "fits"}, {"size_fit": "stretch"}, {"size_fit": "too large"}, {"size_fit": "fits"}]
    scores = {i: fit.Fit(n=i, score=5, why=" Same work as W1. ", missing="") for i in (1, 2, 3)}
    fit.apply_scores(rows, scores)
    assert [r["score"] for r in rows] == [5, 3, 1, None]
    assert rows[0]["why"] == "Same work as W1." and rows[0]["missing"] is None
    assert rows[3]["why"] == "Not scored yet."


def test_expiring_skips_far_future_rows_and_stops_at_the_first_ended(monkeypatch):
    pages = {
        1: [{"End Date": "2040-01-01", "generated_internal_id": "far"},
            {"End Date": "2028-06-01", "generated_internal_id": "in1"}],
        2: [{"End Date": "2027-01-15", "generated_internal_id": "in2"},
            {"End Date": "2026-12-01", "generated_internal_id": "ended"}],
        3: [{"End Date": "2026-01-01", "generated_internal_id": "never-read"}],
    }
    asked = []

    def search(filters, page, sort, order):
        asked.append(page)
        assert (sort, order) == ("End Date", "desc")
        assert filters["award_amounts"] == [{"lower_bound": 250000, "upper_bound": 120000000}]
        return pages.get(page, [])

    monkeypatch.setattr(usaspending, "_search", search)
    got = list(usaspending.expiring(["541715"], "Department of the Army", date(2026, 12, 26),
                                    date(2028, 12, 25), 250_000.0, 120_000_000.9))
    assert [r["key"] for r in got] == ["in1", "in2"]
    assert sorted(asked) == [1, 2, 3]   # read three at a time; page 3's rows are never used
