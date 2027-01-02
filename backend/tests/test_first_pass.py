"""Jev's first look at a new SAM.gov notice (agent/first_pass.py) and its place in the Analyst task."""
from unittest.mock import MagicMock, patch

import pytest

from agent import first_pass
from app.settings import settings
from models.verdict import AnalystVerdict

OPP = {"id": "6b0000000000000000000001", "organization_id": "org1", "source": "sam.gov",
       "title": "Radio parts", "document_text": "scope of work"}


def _answers(choice="No-Bid", bid=0.03, lane=0.2, eligible=0.9, early=0.1):
    rest = (1 - bid) / 2
    return {"decision": {"type": "choice", "choice": choice,
                         "probabilities": {"Bid": bid, "Watch": rest, "No-Bid": rest}},
            "in_lane": {"noul": lane}, "eligible": {"noul": eligible}, "early": {"noul": early}}


# --- when the first look runs -------------------------------------------------------------

def test_a_new_sam_notice_gets_the_first_look():
    assert first_pass.applies(OPP, requested=False)


@pytest.mark.parametrize("change", [
    {"source": "manual"},                                   # a person uploaded it
    {"decision_overridden": True},                          # a person decided it
    {"analyzed_at": "2027-01-01"},                          # the Analyst already judged it (old rows)
    {"analyzed_at": "2027-01-01", "analyzed_by": "analyst"},
    {"company_evidence": "holds a facility clearance"},
])
def test_the_first_look_is_skipped(change):
    assert not first_pass.applies({**OPP, **change}, requested=False)


def test_a_person_asking_always_gets_the_analyst():
    assert not first_pass.applies(OPP, requested=True)


def test_a_first_look_notice_gets_the_first_look_again_on_recheck():
    assert first_pass.applies({**OPP, "analyzed_at": "2027-01-01", "analyzed_by": "first_pass"}, False)


def test_switched_off_means_every_notice_goes_to_the_analyst(monkeypatch):
    monkeypatch.setattr(settings, "FIRST_PASS_ENABLED", False)
    assert not first_pass.applies(OPP, requested=False)


# --- what it decides ----------------------------------------------------------------------

def _look(answers, used=900):
    with patch.object(first_pass, "_ask", return_value=(answers, used)):
        return first_pass.first_look(OPP)


def test_a_real_chance_of_a_bid_goes_to_the_analyst():
    assert _look(_answers("Watch", bid=0.10)) is None
    assert _look(_answers("No-Bid", bid=0.4)) is None
    assert _look(_answers("Bid", bid=0.05)) is None  # Jev's own answer is Bid: never set aside


def test_no_chance_of_a_bid_is_set_aside_as_no_bid():
    v = _look(_answers("No-Bid", bid=0.02, lane=0.1))
    assert isinstance(v, AnalystVerdict)
    assert (v.bid_decision, v.recommended_stage, v.recheck_after_days) == ("No-Bid", "No-Bid", None)
    assert 0 <= v.priority_score <= 34
    assert "First look only" in v.rationale and "does not look like" in v.rationale
    assert v.call_action is None


def test_an_early_notice_is_set_aside_as_watch_and_looked_at_again():
    v = _look(_answers("Watch", bid=0.06, lane=0.7, early=0.9))
    assert (v.bid_decision, v.recommended_stage) == ("Watch", "Discover")
    assert v.recheck_after_days == first_pass.RECHECK_DAYS and v.recheck_reason
    assert 35 <= v.priority_score <= 54
    assert "early-stage" in v.rationale


@pytest.mark.parametrize("answers", [{}, {"decision": {"choice": "Maybe", "probabilities": {"Bid": 0.0}}},
                                     {"decision": {"choice": "No-Bid", "probabilities": {}}}])
def test_an_unreadable_answer_goes_to_the_analyst(answers):
    assert _look(answers) is None


def test_jev_failing_goes_to_the_analyst():
    with patch.object(first_pass, "_ask", side_effect=RuntimeError("402 out of credits")):
        assert first_pass.first_look(OPP) is None


# --- the token limit ----------------------------------------------------------------------

def _run_ask(docs, usages, monkeypatch, limit=1000):
    monkeypatch.setattr(settings, "FIRST_PASS_MAX_TOKENS", limit)
    sent = []

    def ask(state, questions, **_):
        sent.append(state)
        return _answers(), {"input_tokens": usages[len(sent) - 1]}

    with patch("client.jev.ask", ask), \
         patch("agent.company_profile.company_context", return_value=("Acme", "profile")), \
         patch("agent.analyst_agent._format_opportunity", return_value="OPPORTUNITY: header"), \
         patch("client.notice_text_store.full_text", return_value=""):
        _, used = first_pass._ask({**OPP, "document_text": docs})
    return sent, used


def test_a_short_notice_is_sent_whole(monkeypatch):
    sent, used = _run_ask("short text", [300], monkeypatch)
    assert len(sent) == 1 and sent[0]["documents"] == "short text" and used == 300


def test_a_long_notice_is_cut_to_the_token_limit_and_keeps_its_header(monkeypatch):
    sent, _ = _run_ask("x" * 50_000, [900], monkeypatch)
    assert len(sent[0]["documents"]) < 1000 * 4  # about four characters a token, less the fixed part
    assert sent[0]["opportunity"] == "OPPORTUNITY: header"


def test_text_denser_than_the_estimate_is_cut_again_to_what_jev_measured(monkeypatch):
    sent, used = _run_ask("x" * 50_000, [2000, 950], monkeypatch)  # first try read twice the limit
    assert len(sent) == 2 and used == 950
    assert len(sent[1]["documents"]) < len(sent[0]["documents"]) * 0.55


def test_the_whole_text_is_read_when_it_is_longer_than_the_opportunitys_copy():
    with patch("client.notice_text_store.full_text", return_value="the whole text, much longer"):
        assert first_pass._documents({**OPP, "document_text": "a digest"}) == "the whole text, much longer"
    with patch("client.notice_text_store.full_text", return_value=""):
        assert first_pass._documents({**OPP, "document_text": "a digest"}) == "a digest"


# --- keeping the whole text ---------------------------------------------------------------

def test_the_whole_text_is_kept_only_when_it_says_more():
    from client import notice_text_store as store

    rows = MagicMock()
    with patch.object(store, "_rows", return_value=rows):
        store.keep_full_text("o1", "org1", "long " * 100, stored="short")
        assert rows.update_one.called and not rows.delete_one.called
        rows.reset_mock()
        store.keep_full_text("o1", "org1", "same", stored="same")
        assert rows.delete_one.called and not rows.update_one.called


def test_a_store_failure_never_stops_the_documents_step():
    from client import notice_text_store as store

    with patch.object(store, "_rows", side_effect=RuntimeError("mongo down")):
        store.keep_full_text("o1", "org1", "long text", stored="")
        assert store.full_text("o1", "org1") == ""


# --- in the Analyst task ------------------------------------------------------------------

def _run_task(quick, requested=False, human_owned=False):
    from tasks import analyst_tasks as t

    crm = MagicMock()
    crm.apply_verdict.return_value = human_owned
    full = AnalystVerdict(bid_decision="Watch", priority_score=40, rationale="full", recommended_stage="Discover")
    with patch.object(t, "get_crm_store", return_value=crm), \
         patch.object(settings, "SAM_DAILY_SCAN_ENABLED", True), \
         patch.object(t, "analyze_opportunity", return_value=full) as analyst, \
         patch.object(first_pass, "first_look", return_value=quick) as look, \
         patch.object(t, "record_event"), patch.object(t, "_schedule_recheck") as recheck, \
         patch("tasks.action_plan_tasks.request_replan"):
        out = t.analyze_opportunity_task.run(dict(OPP), requested)
    return out, crm, analyst, look, recheck


def _set_aside(decision="No-Bid"):
    return first_pass._verdict(decision, 0.03, _answers(decision))


def test_a_set_aside_notice_never_reaches_the_analyst_and_is_marked():
    out, crm, analyst, _, _ = _run_task(_set_aside())
    assert not analyst.called
    assert crm.apply_verdict.call_args.kwargs["by"] == "first_pass"
    assert out["by"] == "first_pass" and out["decision"] == "No-Bid"


def test_a_notice_the_first_look_passes_gets_the_analyst():
    out, crm, analyst, _, _ = _run_task(None)
    assert analyst.called and crm.apply_verdict.call_args.kwargs["by"] == "analyst"
    assert crm.create_task.called  # the Analyst's Watch still makes its card


def test_a_first_look_watch_is_rechecked_but_makes_no_card():
    _, crm, _, _, recheck = _run_task(_set_aside("Watch"))
    assert not crm.create_task.called and recheck.called


def test_a_requested_run_skips_the_first_look():
    _, _, analyst, look, _ = _run_task(_set_aside(), requested=True)
    assert analyst.called and not look.called
