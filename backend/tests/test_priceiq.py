"""Pricing with PriceIQ: what is sent, what is kept, and that a key is never stored readable."""
import io

from docx import Document

from tasks.pricing_tasks import SEND_CHARS, result_fields, solicitation_file
from utils.secret_box import seal, unseal


def test_the_solicitation_goes_as_one_word_file_without_control_characters():
    data = solicitation_file("Network Support", "W91-25-R-0001", "Section C\x00\x0b\nTask 1: run the help desk\n\n")
    text = "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    assert "Network Support" in text and "W91-25-R-0001" in text and "Task 1: run the help desk" in text
    assert "\x00" not in text and "\x0b" not in text


def test_a_very_long_solicitation_is_cut_not_refused():
    data = solicitation_file("Big", None, ("line of text\n" * (SEND_CHARS // 5)))
    assert len("\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)) <= SEND_CHARS + 100


def test_the_line_keeps_the_total_each_period_and_what_was_estimated():
    summary = {"totals": {"grand_total": 1500.5}, "position_count": 3,
               "periods": [{"year": 1, "label": "Base Period"}, {"year": 2, "label": "Option Year 1"}],
               "by_year": {"2": {"year_total": 800.5}, "1": {"year_total": 700}},
               "staffing_not_from_document": ["Analyst", "Engineer"]}
    f = result_fields(summary, "abc")
    assert f["status"] == "priced" and f["total"] == 1500.5 and f["positions"] == 3
    assert f["periods"] == [{"label": "Base Period", "total": 700}, {"label": "Option Year 1", "total": 800.5}]
    assert f["estimated_staffing"] == 2 and f["proposal_id"] == "abc"


def test_a_key_is_stored_sealed_and_opens_again():
    sealed = seal("piq_secret-value")
    assert "piq_secret-value" not in sealed and unseal(sealed) == "piq_secret-value"
    assert unseal("not-a-sealed-value") is None
