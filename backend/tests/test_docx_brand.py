"""The Nexagen house layout in the rendered .docx: what code guarantees. No model, no network.

    uv run pytest tests/test_docx_brand.py -q
"""
import io
import zipfile

import docx

from agent.proposal_writer import Section, WrittenDocument
from utils.brand import display_name, logo_for, looks_internal, short_name
from utils.docx_writer import render

NEXAGEN = {"name": "NEXAGEN NETWORKS, INC.", "address_lines": ["1670 Route 34 North, Suite 1A"],
           "website": "http://www.nexagen.com", "cage": "3EGC9", "uei": "UFZCFEVTJG77"}


def make_doc():
    return WrittenDocument(title="RFI Response", sections=[
        Section(heading="1. What vehicles do you hold?",
                paragraphs=["Nexagen Response: Nexagen holds the GSA MAS."])],
        disclosure_marking="Proprietary Information")


def rendered(company, page_limit="Seven (7) pages total", rfi=True, counting="Total not to exceed 7 pages."):
    meta = {"company": company, "bid_title": "OSW - DCSA - Information Technology Operations Support Services",
            "volume": "RFI Capability and Technical Response", "rfi": rfi}
    data = render(make_doc(), "HS0021-26-Q-0001", {"page_counting": counting}, meta, page_limit)
    return data, docx.Document(io.BytesIO(data))


def header_text(d):
    return " ".join(p.text for p in d.sections[0].header.paragraphs)


def test_sam_names_are_written_the_way_the_company_writes_them():
    assert display_name("NEXAGEN NETWORKS, INC.") == "Nexagen Networks, Inc."
    assert display_name("Nexagen Networks, Inc.") == "Nexagen Networks, Inc."  # own spelling kept
    assert short_name("NEXAGEN NETWORKS, INC.") == "Nexagen"
    assert short_name("THE AEROSPACE CORPORATION") == "Aerospace"


def test_the_logo_is_nexagen_only():
    assert logo_for("Nexagen Networks, Inc.") is not None
    assert logo_for("Acme Federal LLC") is None


def test_an_internal_org_handle_is_never_printed_as_the_company():
    assert looks_internal("parth-parikh-org") and not looks_internal("Nexagen Networks, Inc.")
    data, d = rendered({"name": "parth-parikh-org"})
    assert "parth-parikh-org" not in data.decode("latin-1")
    assert "[NEEDS: company legal name" in header_text(d)


def test_header_carries_the_legal_name_and_a_short_program_name():
    _, d = rendered(NEXAGEN)
    h = header_text(d)
    assert "Nexagen Networks, Inc." in h and "HS0021-26-Q-0001" in h
    assert "OSW - DCSA - Information Technology…" in h  # cut at a word, not run into the name


def test_headings_use_the_body_font_not_a_theme_font():
    data, _ = rendered(NEXAGEN)
    styles = zipfile.ZipFile(io.BytesIO(data)).read("word/styles.xml").decode()
    heading = styles[styles.index('w:styleId="Heading1"'):]
    heading = heading[:heading.index("</w:style>")]
    assert "asciiTheme" not in heading and 'w:ascii="Times New Roman"' in heading
    assert "284C82" in heading  # Nexagen navy


def test_page_limited_rfi_opens_with_the_compact_cover_and_logo():
    data, d = rendered(NEXAGEN)
    media = [n for n in zipfile.ZipFile(io.BytesIO(data)).namelist() if n.startswith("word/media/")]
    assert media  # the logo
    first_tables = d.tables[:2]
    assert any("OSW - DCSA" in c.text for t in first_tables for row in t.rows for c in row.cells)
    assert any("Submitted by" in c.text for t in first_tables for row in t.rows for c in row.cells)
    assert not d.sections[0].different_first_page_header_footer  # no separate cover page


def test_an_uncounted_cover_is_a_full_page_with_the_band():
    data, d = rendered(NEXAGEN, page_limit="Maximum 5 pages (cover pages do not count)", rfi=False,
                       counting="Cover pages do not count")
    assert d.sections[0].different_first_page_header_footer
    footer = d.sections[0].first_page_footer._element.xml
    assert "wp:anchor" in footer and 'behindDoc="1"' in footer  # the band, behind the text


def test_response_prefix_is_bold():
    _, d = rendered(NEXAGEN)
    p = next(p for p in d.paragraphs if p.text.startswith("Nexagen Response:"))
    assert p.runs[0].bold and p.runs[0].text.strip() == "Nexagen Response:"
