"""Preview blocks and the one-paragraph swap, on a real rendered .docx. No model, no network.

    uv run pytest tests/test_doc_blocks.py -q
"""
import io

import docx
import pytest

from agent.proposal_writer import Section, Table, WrittenDocument
from utils.doc_blocks import BlockChanged, blocks, neighbours, plain_text, replace_paragraph
from utils.docx_writer import render

COMPANY = {"name": "NEXAGEN NETWORKS, INC.", "cage": "3EGC9", "uei": "UFZCFEVTJG77"}


def make_file() -> bytes:
    doc = WrittenDocument(title="Volume I", sections=[
        Section(heading="1. Service Desk", paragraphs=[
            "Nexagen Response: Nexagen runs Tier 1 and Tier 2 support for 2,500 users.",
            "Hours of operation follow the VA schedule. [NEEDS: VA hours]",
            "Peak staffing follows ticket volume across the year."],
            table=Table(caption="Operating model", headers=["Tier", "Role"], rows=[["Tier 1", "Intake"]])),
        Section(heading="2. Transition", bullets=["Week one: onboarding and access for all staff."]),
    ])
    return render(doc, "47QTCA27Q0002", {}, {"company": COMPANY, "bid_title": "VA Desk", "volume": "Volume I"},
                  "Maximum 5 pages (cover pages do not count)")


def find(bs, start):
    return next(b for b in bs if b.get("text", "").startswith(start))


def test_blocks_show_headings_paragraphs_bullets_and_tables_in_order():
    bs = blocks(make_file())
    kinds = [b["kind"] for b in bs]
    assert "heading" in kinds and "para" in kinds and "bullet" in kinds and "table" in kinds
    texts = [b.get("text", "") for b in bs]
    assert texts.index("1. Service Desk") < texts.index("2. Transition")


def test_only_body_paragraphs_and_bullets_are_editable():
    bs = blocks(make_file())
    assert all(not b["editable"] for b in bs if b["kind"] in ("heading", "table"))
    assert find(bs, "Hours of operation")["editable"]
    assert find(bs, "Week one")["editable"]


def test_review_markers_come_through_as_flagged_spans():
    b = find(blocks(make_file()), "Hours of operation")
    assert {"text": "[NEEDS: VA hours]", "flag": True} in b["spans"]


def test_replace_changes_one_paragraph_and_nothing_else():
    content = make_file()
    before = blocks(content)
    target = find(before, "Hours of operation")
    out = replace_paragraph(content, target["id"], target["text"], "The desk is staffed 7am to 7pm Eastern.")
    after = blocks(out)
    changed = [a["id"] for a, b in zip(before, after) if a != b]
    assert changed == [target["id"]]
    assert find(after, "The desk is staffed")["kind"] == "para"


def test_response_lead_stays_bold_and_markers_stay_highlighted():
    content = make_file()
    t = find(blocks(content), "Nexagen Response:")
    out = replace_paragraph(content, t["id"], t["text"], "Nexagen Response: Nexagen staffs both tiers. [NEEDS: ratio]")
    p = next(p for p in docx.Document(io.BytesIO(out)).paragraphs if p.text.startswith("Nexagen Response:"))
    assert p.runs[0].bold and p.runs[0].text.strip() == "Nexagen Response:"
    marker = next(r for r in p.runs if r.text == "[NEEDS: ratio]")
    assert marker.font.highlight_color is not None


def test_a_paragraph_that_changed_in_the_file_is_refused():
    content = make_file()
    t = find(blocks(content), "Hours of operation")
    with pytest.raises(BlockChanged):
        replace_paragraph(content, t["id"], "Hours of operation follow the old schedule.", "x y z w")


def test_a_paragraph_that_moved_is_found_by_its_text():
    content = make_file()
    t = find(blocks(content), "Peak staffing")
    out = replace_paragraph(content, "b1", t["text"], "Peak staffing is set monthly from ticket data.")  # wrong index
    assert find(blocks(out), "Peak staffing is set monthly")


def test_neighbours_give_the_section_and_surrounding_paragraphs():
    content = make_file()
    t = find(blocks(content), "Hours of operation")
    heading, before, after = neighbours(content, t["id"], t["text"])
    assert heading == "1. Service Desk"
    assert before.startswith("Nexagen Response:") and after.startswith("Peak staffing")


def test_plain_text_keeps_the_order_for_a_rewrite():
    text = plain_text(make_file())
    assert text.index("1. Service Desk") < text.index("Hours of operation") < text.index("2. Transition")
