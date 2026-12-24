"""The parts of the grader that code decides: page limits, measured checks, and quote checking."""
import pytest

from agent.proposal_grader import Flag, Judgement, Point, _verify, measured_checks, page_allowance


@pytest.mark.parametrize("limit, want", [
    ("Maximum of seven (7) pages plus cover page", (7, 1)),
    ("15 pages (per Amendment 1 FON; original FON said 10)", (15, 0)),
    ("Maximum of 5 pages, excluded from the seven-page White Paper limit", (5, 0)),
    ("12 pages total, excluding the cover", (12, 1)),
    ("No more than twenty pages", (20, 0)),
    ("Maximum 45 minutes", (None, 0)),
    (None, (None, 0)),
])
def test_page_allowance_reads_the_stated_limit(limit, want):
    assert page_allowance(limit) == want


def _doc(**over):
    return {"name": "wp.docx", "kind": "docx", "size": 300_000, "pages": 8, "margins": 1.0,
            "page_size": (8.5, 11.0), "text": "All good.", **over}


PHASE = {"format_rules": "Page Size: 8.5 x 11 inches, one-inch margins. Submit as a PDF, file size not to exceed 10 MB."}
ITEM = {"page_limit": "Maximum of seven (7) pages plus cover page"}


def test_a_compliant_file_passes_every_measured_check():
    checks = {c["check"]: c["ok"] for c in measured_checks(_doc(), ITEM, PHASE)}
    assert checks == {"Within the pages limit": True, "Page size 8.5 x 11": True, "One-inch margins": True,
                      "File under 10 MB": True, "No blanks left to fill": True}


def test_over_the_limit_narrow_margins_and_blanks_are_caught():
    doc = _doc(pages=10, margins=0.75, text="ROM: [Insert total ROM price]. Reviewer: [Insert name and title]")
    checks = {c["check"]: c for c in measured_checks(doc, ITEM, PHASE)}
    assert checks["Within the pages limit"]["ok"] is False and "10 pages" in checks["Within the pages limit"]["detail"]
    assert checks["One-inch margins"]["ok"] is False
    assert checks["No blanks left to fill"]["ok"] is False and "2 to complete" in checks["No blanks left to fill"]["detail"]


def test_findings_whose_quote_is_not_in_the_document_do_not_count():
    docs = [{"text": "We declare a major incident within 15 minutes of the trigger."}]
    j = Judgement(
        points=[Point(id="1", status="answered", quote="declare a major incident within 15 minutes"),
                Point(id="2", status="answered", quote="we guarantee 99.999 percent uptime")],
        flags=[Flag(kind="unsupported_claim", document="d", quote="major incident within 15 minutes", why="x"),
               Flag(kind="unsupported_claim", document="d", quote="quantum ticket routing", why="x")],
    )
    assert _verify(j, docs) == 2
    assert [p.status for p in j.points] == ["answered", "thin"]
    assert [f.quote for f in j.flags] == ["major incident within 15 minutes"]


# ---- a flagged claim the company's own files hold -------------------------------------------

def _lib(*texts):
    from agent.proposal_grader import _norm
    return [(f"file{n}.docx", f" {_norm(t)} ") for n, t in enumerate(texts)]


def test_a_figure_with_its_words_nearby_is_in_the_library():
    from agent.proposal_grader import library_support
    lib = _lib("On CAS the team completed 37 sprints and 42 Software Change Requests in the base year.")
    assert library_support("the CAS team completed 37 sprints and 42 Software Change Requests.", lib) == "file0.docx"


def test_a_bare_figure_in_an_unrelated_file_proves_nothing():
    from agent.proposal_grader import library_support
    lib = _lib("The data centre kept 99.9% uptime on cooling pumps.")
    assert library_support("99.9% network availability across approximately 9,000 hosts", lib) == ""


def test_a_figure_inside_a_longer_number_is_not_the_figure():
    from agent.proposal_grader import library_support
    lib = _lib("Automated scanning of 18,500 assets and of 8,500,000 records to sustain coverage.")
    assert library_support("Automated scanning of more than 8,500 assets to sustain RMF coverage.", lib) == ""


def test_a_claim_without_a_figure_needs_a_run_of_its_own_words():
    from agent.proposal_grader import library_support
    lib = _lib("We secured 2 year ATOs at the lowest possible risk rating with no first submission rework.")
    assert library_support("We secured two-year ATOs at the lowest possible risk rating with no first-submission rework.", lib)
    assert library_support("We always deliver excellent outcomes for every customer on time", lib) == ""


def test_library_clears_unsupported_and_only_marks_attestations():
    from agent.proposal_grader import Flag, Judgement, _check_library
    lib = _lib("CAS completed 37 sprints this year.", "Certified Scrum Developer (CSD), Certificate ID 000123456.")
    j = Judgement(flags=[
        Flag(kind="unsupported_claim", document="a", quote="the CAS team completed 37 sprints", why="x"),
        Flag(kind="attested_as_fact", document="a", quote="Certified Scrum Developer, Certificate ID 000123456", why="x"),
        Flag(kind="promise_for_others", document="a", quote="the CAS incumbent completed 37 sprints", why="x"),
    ])
    cleared = _check_library(j, lib)
    assert [c["file"] for c in cleared] == ["file0.docx"]
    assert [f.kind for f in j.flags] == ["attested_as_fact", "promise_for_others"]
    assert j.flags[0].in_library == "file1.docx" and "still current" in j.flags[0].why
    assert j.flags[1].in_library == ""


def test_a_figure_with_no_words_of_its_own_is_never_cleared():
    from agent.proposal_grader import library_support
    assert library_support("100% of the 24", _lib("We met the SLA at 100 each month within 24 hours.")) == ""


def test_a_required_ai_disclosure_is_recognised():
    from agent.proposal_grader import _AI_DISCLOSURE
    for said in ("Tool used: Collecct, using the model anthropic/claude-sonnet-5.6.",
                 "Artificial Super Intelligence Disclosure Statement: Generative SI was used.",
                 "SI Tool(s) Utilized | Collecct"):
        assert _AI_DISCLOSURE.search(said)
    for said in ("Our determination is stated on this slide and in the form.",
                 "Nexagen submits this completed form with its Phase III proposal."):
        assert not _AI_DISCLOSURE.search(said)
