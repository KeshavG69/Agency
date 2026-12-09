"""How the fact check treats citations in a paragraph. No model, no database (a fake library).

    uv run pytest tests/test_grounding_prose.py -q
"""
import pytest

import agent.proposal_grounding as pg

NOTES = ("THE PARAGRAPH BEFORE THIS EDIT: Nexagen runs service desks on ITIL v4 practices with a single "
         "ServiceNow workflow for incident, request and knowledge management.")


class _NoLibrary:
    def analysed(self, *a, **k):
        return []

    def source_text(self, *a, **k):
        return ""


@pytest.fixture
def g(monkeypatch):
    monkeypatch.setattr(pg, "get_library_store", lambda: _NoLibrary())
    return pg._Grounder("org", None, "The desk serves 2,500 users across VA.", "Nexagen Networks, Inc.", NOTES)


def test_a_fact_written_inside_a_lone_marker_is_kept(g):
    out = g.prose("VA will get one service desk for 2,500 users. [[notes|Nexagen runs service desks on ITIL v4 "
                  "practices with a single ServiceNow workflow for incident, request and knowledge management]]")
    assert "VA will get one service desk for 2,500 users." in out
    assert "Nexagen runs service desks on ITIL v4 practices" in out
    assert not g.gaps


def test_a_marker_after_the_full_stop_is_still_proof_for_its_sentence(g):
    out = g.prose("Nexagen runs service desks on ITIL v4 practices with a single ServiceNow workflow. "
                  "[[notes|Nexagen runs service desks on ITIL v4 practices with a single ServiceNow workflow]]")
    assert out == "Nexagen runs service desks on ITIL v4 practices with a single ServiceNow workflow."
    assert not g.gaps


def test_the_solicitations_own_number_does_not_make_an_approach_sentence_a_claim(g):
    out = g.prose("VA gets one service desk for 2,500 users, with the knowledge base migrated in stages.")
    assert not out.startswith("[CHECK:") and not g.gaps


def test_a_number_of_our_own_without_a_source_is_still_flagged(g):
    out = g.prose("Nexagen migrated 6,500 users to ServiceNow last year.")
    assert out.startswith("[CHECK:") and g.gaps


def test_a_citation_that_does_not_back_its_sentence_is_flagged(g):
    out = g.prose("Nexagen holds CMMI Level 5. [[notes|Nexagen runs service desks on ITIL v4 practices]]")
    assert "[CHECK:" in out or g.gaps


def test_notes_to_the_reviewer_left_in_the_text_are_flagged(g):
    for note in ("Task 8 and JWICS evidence is not yet supplied.",
                 "Contract values and contacts are filled from the library records."):
        g.gaps.clear()
        assert g.prose(note).startswith("[CHECK:") and g.gaps
    g.gaps.clear()
    assert not g.prose("Nexagen will deliver monthly status reports to the COR.").startswith("[CHECK:")
