"""Out-of-credits errors are named plainly and never retried; a CUI request a person acted on stays theirs."""
from types import SimpleNamespace

import pytest

from utils.ai_errors import out_of_credits
from utils.structured import RunFailed, run_structured

# The messages OpenRouter actually sent us when the account ran dry.
REAL = [
    "Error code: 403 - {'error': {'message': 'Key limit exceeded (total limit). Manage it using ...'}}",
    "Error code: 402 - {'error': {'message': 'This request would exceed your available credits given your "
    "current in-flight requests.', 'metadata': {'reason': 'in_flight_budget_exhausted'}}}",
]


@pytest.mark.parametrize("msg", REAL)
def test_real_openrouter_credit_errors_are_recognised(msg):
    assert out_of_credits(RuntimeError(msg))


def test_a_wrapped_credit_error_is_recognised_through_its_cause():
    try:
        try:
            raise RuntimeError(REAL[0])
        except RuntimeError as inner:
            raise ValueError("unusable output") from inner
    except ValueError as outer:
        assert out_of_credits(outer)


@pytest.mark.parametrize("msg", ["Read timed out", "Expecting value: line 1 column 1", "429 rate limited", None])
def test_other_errors_are_not_credit_errors(msg):
    assert not out_of_credits(msg if msg is None else RuntimeError(msg))


def test_run_structured_stops_at_once_on_a_failed_run_with_no_credits():
    calls = []

    class Agent:
        def run(self, message):
            calls.append(message)
            return SimpleNamespace(status="ERROR", content=REAL[1])

    with pytest.raises(RunFailed) as err:
        run_structured(Agent, "hi", dict, label="test", max_attempts=3)
    assert len(calls) == 1 and out_of_credits(err.value)


def _opp(existing):
    return {"source": "sam.gov", "notice_id": "n1", "title": "Bid", "restricted_documents": existing}


def _run_check(monkeypatch, existing, documents):
    import agent.restricted_docs as rd
    import client.crm_store as cs
    import utils.sam_documents as sd

    saved = []
    crm = SimpleNamespace(get_opportunity=lambda oid, org: _opp(existing),
                          set_restricted_documents=lambda oid, org, req: saved.append(req))
    monkeypatch.setattr(cs, "get_crm_store", lambda: crm)
    monkeypatch.setattr(sd, "list_attachments", lambda nid: [])
    monkeypatch.setattr(sd, "notice_description", lambda nid: "CUI documents available upon request")
    monkeypatch.setattr(rd, "read_notice", lambda t, d, p: rd.RestrictedReading(
        restricted=True, documents=documents, quote="available upon request"))
    import agent.company_profile as cp
    monkeypatch.setattr(cp, "company_card", lambda org: {"name": "Acme"})
    return rd.check_opportunity("o1", "org1"), saved


def test_a_request_the_person_acted_on_is_never_rewritten(monkeypatch):
    mine = {"documents": ["Solicitation (CUI)"], "subject": "My subject", "body": "My words", "status": "draft_created"}
    got, saved = _run_check(monkeypatch, mine, ["Solicitation (CUI)"])
    assert got["body"] == "My words" and got["status"] == "draft_created" and saved == []


def test_newly_listed_documents_are_flagged_beside_the_persons_request(monkeypatch):
    mine = {"documents": ["Solicitation (CUI)"], "subject": "S", "body": "My words", "status": "draft_created"}
    got, saved = _run_check(monkeypatch, mine, ["Solicitation (CUI)", "Attachment 5: DD 254 (CUI)"])
    assert got["body"] == "My words" and got["new_documents"] == ["Attachment 5: DD 254 (CUI)"]
    assert saved and saved[-1]["body"] == "My words"


def test_an_untouched_draft_is_still_redrafted(monkeypatch):
    old = {"documents": ["Solicitation (CUI)"], "subject": "S", "body": "old text", "status": "drafted"}
    got, saved = _run_check(monkeypatch, old, ["Solicitation (CUI)", "Attachment 1a (CUI)"])
    assert got["status"] == "drafted" and "Attachment 1a (CUI)" in got["body"]
