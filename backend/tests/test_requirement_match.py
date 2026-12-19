"""Pairing a re-read checklist with the old one (exact titles, then Jev), and the blocker check."""
from types import SimpleNamespace

import pytest

import client.jev as jev
from utils.requirement_match import pair


def _items(*titles):
    return [{"title": t} for t in titles]


def test_exact_titles_pair_without_asking_jev(monkeypatch):
    monkeypatch.setattr(jev, "decide", lambda *a, **k: pytest.fail("Jev should not be asked"))
    old = _items("White Paper", "Key Personnel Résumés")
    got = pair(_items("Key Personnel Résumés", "White Paper"), old)
    assert got[0] is old[1] and got[1] is old[0]


def test_reworded_titles_pair_through_jev(monkeypatch):
    old = _items("Personnel and Facilities", "Past Performance Questionnaire")
    monkeypatch.setattr(jev, "decide", lambda state, questions, **k: {
        "new_1": {"choice": "earlier_1", "probabilities": {"earlier_1": 0.93, "none": 0.07}},
        "new_2": {"choice": "earlier_2", "probabilities": {"earlier_2": 0.88, "none": 0.12}},
    })
    got = pair(_items("Personnel and Facilities (Attachment 2)", "Past Performance Questionnaire (Attachment 4)"), old)
    assert got == {0: old[0], 1: old[1]}


def test_unsure_or_none_answers_leave_the_item_new(monkeypatch):
    old = _items("Milestone Payment Plan")
    monkeypatch.setattr(jev, "decide", lambda *a, **k: {
        "new_1": {"choice": "earlier_1", "probabilities": {"earlier_1": 0.4, "none": 0.6}},
        "new_2": {"choice": "none", "probabilities": {"earlier_1": 0.1, "none": 0.9}},
    })
    assert pair(_items("Pricing Workbook", "Data Rights Table"), old) == {}


def test_two_new_items_cannot_take_one_old_item(monkeypatch):
    old = _items("Résumés")
    monkeypatch.setattr(jev, "decide", lambda *a, **k: {
        "new_1": {"choice": "earlier_1", "probabilities": {"earlier_1": 0.7}},
        "new_2": {"choice": "earlier_1", "probabilities": {"earlier_1": 0.95}},
    })
    assert pair(_items("Key Personnel Resumes", "Resumes (Attachment 3)"), old) == {1: old[0]}


def test_jev_down_keeps_exact_pairs_only(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(jev, "decide", boom)
    old = _items("White Paper", "Personnel and Facilities")
    got = pair(_items("White Paper", "Personnel and Facilities (Attachment 2)"), old)
    assert got == {0: old[0]}


def test_blocker_the_library_answers_is_reported(monkeypatch):
    import client.library_graph as lg
    from agent.blocker_check import disproved_blockers

    monkeypatch.setattr(lg, "search_passages", lambda q, org, k=6: [
        {"name": "J7 DevSecOps Phase 1.docx", "text": "Nexagen holds a Top Secret Facility Clearance with Secret storage."}])
    monkeypatch.setattr(jev, "decide", lambda *a, **k: {"has_it": {"noul": 0.96}})
    verdict = SimpleNamespace(risk_factors=[
        SimpleNamespace(factor="eligibility", severity="blocker", note="No Top Secret facility clearance"),
        SimpleNamespace(factor="competition", severity="blocker", note="Incumbent is entrenched"),  # not checkable
    ])
    text = disproved_blockers("org", verdict)
    assert "Top Secret Facility Clearance" in text and "Incumbent" not in text


def test_blocker_stays_when_the_library_is_unsure(monkeypatch):
    import client.library_graph as lg
    from agent.blocker_check import disproved_blockers

    monkeypatch.setattr(lg, "search_passages", lambda q, org, k=6: [{"name": "x", "text": "We value security."}])
    monkeypatch.setattr(jev, "decide", lambda *a, **k: {"has_it": {"noul": 0.3}})
    verdict = SimpleNamespace(risk_factors=[
        SimpleNamespace(factor="eligibility", severity="blocker", note="No Top Secret facility clearance")])
    assert disproved_blockers("org", verdict) == ""
