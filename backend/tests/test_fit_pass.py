"""Page-limit fit: what a shortened passage may and may not do. No model, no network.

    uv run pytest tests/test_fit_pass.py -q
"""
import utils.fit_pass as fp
from agent.proposal_writer import Section, WrittenDocument

OLD = ("Staffing Plan: TeraSense fills all ten positions by 1 February 2027 and sends the COR the "
       "Employee Matrix within two business days of award, which lets the Government start CAC "
       "processing early. [NEEDS: named candidate]")


def test_a_true_shortening_is_kept():
    new = ("Staffing Plan: TeraSense fills all ten positions by 1 February 2027 and sends the COR "
           "the Employee Matrix within two business days of award. [NEEDS: named candidate]")
    assert fp.rejected(OLD, new) is None


def test_a_dropped_marker_is_refused():
    assert fp.rejected(OLD, "Staffing Plan: TeraSense fills all ten positions by 1 February 2027.") == "marker changed"


def test_a_new_number_is_refused():
    new = "Staffing Plan: TeraSense fills all ten positions by 1 February 2027 with 98% retention. [NEEDS: named candidate]"
    assert fp.rejected(OLD, new) == "number added"


def test_a_lost_label_is_refused():
    new = "TeraSense fills all ten positions by 1 February 2027. [NEEDS: named candidate]"
    assert fp.rejected(OLD, new) == "label changed"


def test_fit_shortens_until_within_the_limit(monkeypatch):
    doc = WrittenDocument(title="V1", sections=[Section(heading="1.0", paragraphs=[OLD, OLD])])
    short = ("Staffing Plan: TeraSense fills all ten positions by 1 February 2027. "
             "[NEEDS: named candidate]")
    monkeypatch.setattr(fp, "_call", lambda items, voice: [short for _ in items])
    measure = lambda: 20 if doc.sections[0].paragraphs[0] == OLD else 14  # noqa: E731
    assert fp.fit_document(doc, measure, 15) == 14
    assert doc.sections[0].paragraphs == [short, short]


def test_a_bad_shortening_keeps_the_old_text(monkeypatch):
    doc = WrittenDocument(title="V1", sections=[Section(heading="1.0", paragraphs=[OLD])])
    monkeypatch.setattr(fp, "_call", lambda items, voice: ["Staffing Plan: done."])
    assert fp.fit_document(doc, lambda: 20, 15) == 20
    assert doc.sections[0].paragraphs == [OLD]
