"""What CODE guarantees around the Standards reviewer, whatever the agent says. No model, no network.

    uv run pytest tests/test_standards_reviewer.py -q

The agent's judgement (is X still the standard?) is measured separately by
scripts/eval_standards.py against real cases, because it needs the model and the web.
"""
import pytest

from agent.proposal_writer import Cited, PersonBio, Reference, Section, Table, WrittenDocument
from agent.standards_reviewer import Finding, StandardsReview, apply_review, printed_blocks, review_standards


def make_doc() -> WrittenDocument:
    ref = Reference(contract_number="W91-21-C-0042",
                    scope=Cited(text="Nexagen ran DIACAP accreditation for 40 systems."))
    ref._facts = [("Contract number", "W91-21-C-0042"), ("Role", "Prime")]
    person = PersonBio(name="Priya Raman", proposed_position="Program Manager",
                       summary=[Cited(text="Priya leads ITIL v3 service management.")],
                       employment=[Cited(text="Acme Corp, ISSO, 2018-2021")])
    person._facts = [("Certifications", "CISSP, ISO/IEC 27001:2013 Lead Auditor")]
    return WrittenDocument(
        title="Volume I, Technical Approach",
        sections=[
            Section(heading="Security",
                    paragraphs=["We authorize systems under DIACAP. Our staff are DoD 8570 compliant.",
                                "We migrated 40 systems from DIACAP to RMF in 2016."],
                    bullets=["Registered in SAM.gov with DUNS 123456789."],
                    table=Table(caption="Tools", headers=["Area", "Tool"],
                                rows=[["Browser", "Internet Explorer 11"]]),
                    references=[ref], people=[person]),
        ],
        assumptions=["The government provides ITIL v3 tooling."],
        choices=["I mentioned DIACAP because the library did."],  # reviewer-only: not printed
    )


def blocks_of(doc):
    return [b for b in printed_blocks(doc) if b[1]]


def idx(blocks, needle):
    return next(i for i, (_, t, _) in enumerate(blocks) if needle in t)


def finding(blocks, needle, quote, replacement="", verdict="superseded", url="https://example.gov/x",
            certain=False, about_company=False):
    return Finding(block=idx(blocks, needle), quote=quote, verdict=verdict, current="current",
                   replacement=replacement, why="It changed.", source_url=url, certain=certain,
                   about_company=about_company)


# ---- what the agent is shown ---------------------------------------------------------------------

def test_every_printed_string_is_shown_including_tables_and_copied_facts():
    texts = [t for _, t, _ in blocks_of(make_doc())]
    assert any("Internet Explorer 11" in t for t in texts)              # a table cell
    assert any("27001:2013 Lead Auditor" in t for t in texts)          # a fact code copied in
    assert any("DUNS" in t for t in texts)                             # a bullet
    assert any("ITIL v3 tooling" in t for t in texts)                  # an assumption
    assert not any("because the library did" in t for t in texts)     # reviewer-only field


def test_copied_records_are_marked_fact_and_writer_text_prose():
    kinds = {t: k for k, t, _ in blocks_of(make_doc())}
    assert kinds["Certifications: CISSP, ISO/IEC 27001:2013 Lead Auditor"] == "fact"
    assert kinds["Acme Corp, ISSO, 2018-2021"] == "fact"
    assert kinds["We authorize systems under DIACAP. Our staff are DoD 8570 compliant."] == "prose"


# ---- what code does with the findings ------------------------------------------------------------

def test_superseded_term_in_prose_is_replaced_with_source():
    doc = make_doc(); b = blocks_of(doc)
    review = StandardsReview(findings=[finding(b, "authorize systems", "DIACAP", "the Risk Management Framework (RMF)")])
    lines, n = apply_review(b, review)
    assert doc.sections[0].paragraphs[0].startswith("We authorize systems under the Risk Management Framework (RMF).")
    assert n["replaced"] == 1 and "Source: https://example.gov/x" in lines[0]


def test_replacement_inside_a_table_cell():
    doc = make_doc(); b = blocks_of(doc)
    apply_review(b, StandardsReview(findings=[finding(b, "Internet Explorer", "Internet Explorer 11", "Microsoft Edge")]))
    assert doc.sections[0].table.rows[0][1] == "Microsoft Edge"


def test_not_standard_with_empty_replacement_is_removed_and_tidied():
    doc = make_doc(); b = blocks_of(doc)
    review = StandardsReview(findings=[finding(b, "8570", " Our staff are DoD 8570 compliant.", "", "not_standard")])
    lines, n = apply_review(b, review)
    assert doc.sections[0].paragraphs[0] == "We authorize systems under DIACAP."
    assert n["removed"] == 1 and lines[0].startswith("Removed")


def test_a_quote_that_is_not_in_the_block_is_dropped():
    doc = make_doc(); b = blocks_of(doc)
    before = doc.sections[0].paragraphs[0]
    _, n = apply_review(b, StandardsReview(findings=[finding(b, "authorize systems", "DITSCAP", "RMF")]))
    assert doc.sections[0].paragraphs[0] == before and n["dropped"] == 1


def test_a_finding_pointing_at_a_missing_block_is_dropped():
    doc = make_doc(); b = blocks_of(doc)
    f = Finding(block=999, quote="DIACAP", verdict="superseded", current="RMF", why="x", source_url="https://x")
    _, n = apply_review(b, StandardsReview(findings=[f]))
    assert n["dropped"] == 1


def test_a_term_the_solicitation_uses_is_left_alone():
    doc = make_doc(); b = blocks_of(doc)
    before = doc.sections[0].bullets[0]
    _, n = apply_review(b, StandardsReview(findings=[finding(b, "DUNS", "DUNS 123456789", "UEI")]),
                        solicitation="Offerors shall provide their DUNS 123456789 number.")
    assert doc.sections[0].bullets[0] == before and n["dropped"] == 1


def test_facts_about_a_person_are_flagged_never_rewritten():
    doc = make_doc(); b = blocks_of(doc)
    person = doc.sections[0].people[0]
    lines, n = apply_review(b, StandardsReview(findings=[
        finding(b, "27001:2013 Lead", "ISO/IEC 27001:2013 Lead Auditor", "ISO/IEC 27001:2022 Lead Auditor")]))
    assert dict(person._facts)["Certifications"] == "CISSP, ISO/IEC 27001:2013 Lead Auditor"
    assert n["flagged"] == 1 and n["replaced"] == 0 and lines[0].startswith("Check")


def test_no_source_link_means_flag_only():
    doc = make_doc(); b = blocks_of(doc)
    before = doc.assumptions[0]
    _, n = apply_review(b, StandardsReview(findings=[finding(b, "ITIL v3 tooling", "ITIL v3", "ITIL 4", url="")]))
    assert doc.assumptions[0] == before and n["flagged"] == 1


def test_duplicate_findings_count_once():
    doc = make_doc(); b = blocks_of(doc)
    f = finding(b, "authorize systems", "DIACAP", "RMF")
    _, n = apply_review(b, StandardsReview(findings=[f, f]))
    assert n["replaced"] == 1 and n["dropped"] == 1


def test_two_findings_in_one_block_both_apply():
    doc = make_doc(); b = blocks_of(doc)
    review = StandardsReview(findings=[finding(b, "authorize systems", "DIACAP", "RMF"),
                                       finding(b, "authorize systems", "DoD 8570", "DoDM 8140.03")])
    apply_review(b, review)
    assert doc.sections[0].paragraphs[0] == "We authorize systems under RMF. Our staff are DoDM 8140.03 compliant."


def test_a_failing_review_never_costs_the_document(monkeypatch):
    import agent.standards_reviewer as sr

    def boom(*a, **k):
        raise RuntimeError("model down")

    monkeypatch.setattr(sr, "run_structured", boom)
    doc = make_doc()
    before = doc.model_dump()
    lines, n = review_standards(doc, "solicitation text", "Volume I")
    assert n == {"failed": 1} and "didn't run" in lines[0]
    assert doc.model_dump() == before


def test_a_certain_well_known_retirement_is_replaced_without_a_search():
    doc = make_doc(); b = blocks_of(doc)
    _, n = apply_review(b, StandardsReview(findings=[finding(b, "ITIL v3 tooling", "ITIL v3", "ITIL 4", url="", certain=True)]))
    assert doc.assumptions[0] == "The government provides ITIL 4 tooling." and n["replaced"] == 1


def test_a_claim_about_what_the_company_holds_is_never_upgraded():
    doc = make_doc(); b = blocks_of(doc)
    before = doc.sections[0].bullets[0]
    lines, n = apply_review(b, StandardsReview(findings=[
        finding(b, "DUNS", "DUNS 123456789", "UEI", certain=True, about_company=True)]))
    assert doc.sections[0].bullets[0] == before and n["flagged"] == 1 and lines[0].startswith("Check")


def test_a_slow_review_is_abandoned_and_the_document_goes_ahead(monkeypatch):
    import time as _time

    import agent.standards_reviewer as sr

    def slow(*a, **k):
        _time.sleep(2)
        return StandardsReview(findings=[])

    monkeypatch.setattr(sr, "run_structured", slow)
    monkeypatch.setattr(sr, "REVIEW_SECONDS", 0.2)
    t = _time.monotonic()
    lines, n = review_standards(make_doc(), "", "Volume I")
    assert _time.monotonic() - t < 1.5
    assert n == {"failed": 1} and "didn't finish in time" in lines[0]
