"""Company identity typed by the writer, and stray **markdown**. No model, no network.

    uv run pytest tests/test_identity_and_markdown.py -q
"""
import io

import docx

from agent.proposal_grounding import _SELF_NOTE
from agent.proposal_writer import Section, WrittenDocument
from tasks.proposal_tasks import _identity_check
from utils.docx_writer import render

CARD = {"name": "NEXAGEN NETWORKS, INC.", "address_lines": ["1670 Route 34 North, Suite 1A", "Wall Township, NJ 07727"],
        "uei": "UFZCFEVTJG77", "cage": "3EGC9"}


def test_an_old_address_from_a_past_proposal_is_flagged():
    got = _identity_check("Address: 8998 Rt 18, Suite 201, Old Bridge, NJ 08857", CARD)
    assert got and "isn't your registered address" in got[0]


def test_the_registered_address_passes():
    assert _identity_check("Our office is at 1670 Route 34 North, Suite 1A, Wall Township, NJ.", CARD) == []


def test_a_wrong_cage_code_is_flagged():
    assert any("CAGE" in g for g in _identity_check("CAGE Code: 1ABC2", CARD))


def test_no_record_means_no_check():
    assert _identity_check("8998 Rt 18, Old Bridge", {"address_lines": [], "uei": None}) == []


def test_a_sentence_about_the_markers_is_a_reviewer_note():
    assert _SELF_NOTE.search("We mark capability areas lacking a proven contract as [NEEDS] in the text.")
    assert not _SELF_NOTE.search("Nexagen marks each ticket as resolved only after the user confirms.")
    assert _SELF_NOTE.search("Nexagen's role on CAS CENTRIX-M and its scale figures are unconfirmed.")


def test_markdown_bold_prints_bold_not_asterisks():
    doc = WrittenDocument(title="T", sections=[Section(paragraphs=["**Scope:** Nexagen runs the desk."])])
    d = docx.Document(io.BytesIO(render(doc, None, {}, {"company": CARD}, None)))
    p = next(p for p in d.paragraphs if "Scope:" in p.text)
    assert "**" not in p.text and p.runs[0].bold and p.runs[0].text == "Scope:"


def test_untitled_opening_lines_of_an_rfi_move_to_the_reviewer():
    from agent.proposal_writer import _lift_preamble

    doc = WrittenDocument(title="RFI", sections=[
        Section(paragraphs=["Nexagen would bid as prime.", "Scale figures are unconfirmed."]),
        Section(heading="6.1 Company", paragraphs=["Nexagen Response: We are an EDWOSB."])])
    _lift_preamble(doc)
    assert [s.heading for s in doc.sections] == ["6.1 Company"]
    assert "Nexagen would bid as prime." in doc.choices[-1]


def test_a_titled_first_section_stays():
    from agent.proposal_writer import _lift_preamble

    doc = WrittenDocument(title="RFI", sections=[Section(heading="6.1 Company", paragraphs=["x"]),
                                                 Section(heading="6.2 NAICS", paragraphs=["y"])])
    _lift_preamble(doc)
    assert len(doc.sections) == 2 and not doc.choices


def test_assumptions_about_the_draft_move_to_the_reviewer():
    from agent.proposal_writer import _sort_assumptions

    doc = WrittenDocument(title="V3", sections=[Section(heading="1", paragraphs=["x"])], assumptions=[
        "TeraSense limits this volume to 12 pages total and 4 pages per reference.",
        "No teaming partner is proposed, per the reviewer's note.",
        "The Government provides workstations in Elizabeth City, North Carolina.",
        "The staff work 0800 to 1700 Eastern Time, Monday through Friday."])
    _sort_assumptions(doc)
    assert doc.assumptions == ["The Government provides workstations in Elizabeth City, North Carolina.",
                               "The staff work 0800 to 1700 Eastern Time, Monday through Friday."]
    assert len(doc.choices) == 2


def test_filename_keeps_accented_letters_readable():
    from tasks.proposal_tasks import _filename

    assert _filename("Key Personnel Résumés") == "Key Personnel Resumes.docx"
    assert _filename("Proposal Cross-Reference / Compliance Matrix") == "Proposal Cross-Reference Compliance Matrix.docx"


def test_writer_summary_fields_accept_text_or_list():
    from tasks.proposal_tasks import _as_list

    assert _as_list(["Filled the form", " Kept the header "]) == ["Filled the form", "Kept the header"]
    assert _as_list("Filled the government's form, three times") == ["Filled the government's form, three times"]
    assert _as_list("- Signature needed\n- Date of award") == ["Signature needed", "Date of award"]
    assert _as_list(None) == [] and _as_list(7) == []
