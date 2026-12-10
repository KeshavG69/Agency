"""The capability matrix's proof rules: what a piece of evidence can lift a score to, and when a
piece of evidence counts at all (agent/capability_agent.py)."""
from agent.capability_agent import _prove, ceiling
from models.capability import Evidence


def ev(kind, match="same", verified=True, recent=False):
    return Evidence(kind=kind, source_id="f1", quote="q", claim="c", match=match,
                    verified=verified, recent=recent)


def test_ceiling_by_kind():
    assert ceiling([]) == 1
    assert ceiling([ev("contract", recent=True)]) == 5
    assert ceiling([ev("contract")]) == 4
    assert ceiling([ev("contract", match="related", recent=True)]) == 3
    # A past proposal describing this exact work is the company's own statement of capability.
    assert ceiling([ev("document")]) == 3
    assert ceiling([ev("document", match="related")]) == 2
    assert ceiling([ev("person")]) == 2


def test_unverified_evidence_lifts_nothing():
    assert ceiling([ev("contract", recent=True, verified=False)]) == 1


class FakeGrounder:
    def __init__(self, text):
        self.text = text

    def proven(self, claim, source_id, quote, allowed, part=None):
        return source_id in allowed and quote in self.text

    def _load(self, source_id):
        return self.text.lower(), set()


FILES = {
    "f1": {"name": "HAZMAT proposal.docx", "category": "past_proposal", "contracts": [
        {"contract_number": "W9124M-23-C-0007", "end_date": "2099-01-01"}]},
    "r1": {"name": "Jane Doe resume.docx", "category": "resume"},
}


def test_quote_must_be_in_the_named_file():
    g = FakeGrounder("all documentation (MSDS, SDS, and HWPS) will be kept on file")
    good = Evidence(kind="document", source_id="f1", quote="will be kept on file", claim="c", match="same")
    _prove(good, FILES, g)
    assert good.verified and good.file == "HAZMAT proposal.docx"
    bad = Evidence(kind="document", source_id="f1", quote="never said", claim="c", match="same")
    _prove(bad, FILES, g)
    assert not bad.verified
    unknown = Evidence(kind="document", source_id="nope", quote="kept on file", claim="c", match="same")
    _prove(unknown, FILES, g)
    assert not unknown.verified


def test_contract_recency_comes_from_the_library_record():
    g = FakeGrounder("TeraSense provides 3ID G4 support under W9124M-23-C-0007")
    e = Evidence(kind="contract", source_id="f1", quote="provides 3ID G4 support", claim="c",
                 match="same", contract_number="W9124M-23-C-0007")
    _prove(e, FILES, g)
    assert e.verified and e.recent
    # A number the file doesn't hold is dropped, and without a record it can't be recent.
    e2 = Evidence(kind="contract", source_id="f1", quote="provides 3ID G4 support", claim="c",
                  match="same", contract_number="N00000-99-C-1234")
    _prove(e2, FILES, g)
    assert e2.verified and e2.contract_number is None and not e2.recent


def test_a_resume_is_a_person_whatever_the_model_called_it():
    g = FakeGrounder("ten years of protocol work")
    e = Evidence(kind="contract", source_id="r1", quote="ten years of protocol work", claim="c", match="same")
    _prove(e, FILES, g)
    assert e.kind == "person" and ceiling([e]) == 2
