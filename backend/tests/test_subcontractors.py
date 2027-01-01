"""Subcontractors on a bid: what the plan's readers are told, and what a person may type in."""
import pytest
from fastapi import HTTPException

from routers.subcontractors import SubIn, _clean
from utils.team import team_text


def _sub(**kw):
    return {"id": "s1", "name": "Acme Corp", "work": "Runs the help desk.",
            "roles": [{"title": "Network Engineer", "people": 2}, {"title": "Help Desk Lead", "people": 1}], **kw}


def test_no_subcontractor_adds_nothing():
    # Any text here would change the mark every document was written from, and the next build
    # would rewrite every document on every bid.
    assert team_text([]) == ""
    assert team_text(None) == ""
    assert team_text([{"name": "  "}]) == ""


def test_names_work_and_roles_are_given_to_the_writers():
    text = team_text([_sub(), {"name": "Orbit Labs", "work": "", "roles": []}])
    assert "- Acme Corp: Runs the help desk. Brings: 2 Network Engineer, Help Desk Lead." in text
    assert "- Orbit Labs" in text
    assert "not proven by the company's library" in text
    assert "overrides any line above" in text
    assert text.startswith("\n\n")


def test_a_changed_team_changes_the_mark():
    assert team_text([_sub()]) != team_text([_sub(work="Runs the network.")])


def test_name_is_needed_and_tidied():
    with pytest.raises(HTTPException) as e:
        _clean(SubIn(name="   "), [])
    assert e.value.status_code == 400
    assert _clean(SubIn(name="  Acme   Corp "), [])["name"] == "Acme Corp"


def test_same_company_twice_is_refused_but_its_own_edit_is_not():
    have = [{"id": "s1", "name": "Acme Corp"}]
    with pytest.raises(HTTPException) as e:
        _clean(SubIn(name="acme corp"), have)
    assert e.value.status_code == 409
    assert _clean(SubIn(name="Acme Corp"), have, "s1")["name"] == "Acme Corp"


def test_only_what_was_sent_is_changed():
    assert _clean(SubIn(agreement="signed"), []) == {"agreement": "signed"}
    with pytest.raises(HTTPException):
        _clean(SubIn(agreement="done"), [])


def test_bad_email_is_refused_and_empty_roles_dropped():
    with pytest.raises(HTTPException):
        _clean(SubIn(contact_email="dana at acme"), [])
    out = _clean(SubIn(contact_email=" Dana@Acme.com ", roles=[{"title": " "}, {"title": "PM", "people": 3}]), [])
    assert out == {"contact_email": "dana@acme.com", "roles": [{"title": "PM", "people": 3}]}


_SAM = {"legal_business_name": "ACME CORP LLC", "uei": "ABCDEF123456", "cage_code": "1AB23",
        "business_types": ["Woman Owned Small Business"], "naics": ["541512", "541519"]}
_AWARD = {"award_id": "W91-0001", "agency": "Department of Defense", "sub_agency": "Department of the Army",
          "obligated": 1250000.4, "start_date": "2024-01-01", "end_date": "2026-12-31",
          "description": "HELP  DESK\nSUPPORT"}
_FACTS = {"facts": [
    {"kind": "certification", "text": "Holds ISO 27001.", "file": "Capability.pdf",
     "quote": "certified to ISO 27001 since 2021", "verified": True},
    {"kind": "fact", "text": "Unproven claim.", "file": "Capability.pdf", "quote": "x", "verified": False}]}


def test_with_no_files_only_the_government_records_are_given():
    text = team_text([_sub(sam=_SAM, awards=[_AWARD])])
    assert "* SAM.gov: registered as ACME CORP LLC; UEI ABCDEF123456; CAGE 1AB23; business types: Woman Owned Small Business; NAICS: 541512, 541519." in text
    assert "* USAspending (prime contract awarded to it): W91-0001, Department of the Army, $1,250,000, 2024-01-01 to 2026-12-31: HELP DESK SUPPORT." in text
    assert "No files from it and no note: only basic information is known" in text
    assert "subcontractor_info(" not in text.split("Name each subcontractor")[0]
    # Nothing at all on record is said too, so a writer does not go looking.
    assert "Nothing is recorded about it beyond its name and work." in team_text([_sub()])


def test_with_files_the_writer_is_sent_to_read_them_and_nothing_is_pasted():
    docs = {"s1": [{"name": "Capability.pdf", "chars": 9000}, {"name": "Scan.pdf", "chars": 0}]}
    text = team_text([_sub(sam=_SAM, awards=[_AWARD], profile=_FACTS)], docs)
    assert 'The company holds 1 file from it ("Capability.pdf").' in text
    assert 'call subcontractor_info("Acme Corp")' in text
    assert "SAM.gov: registered as ACME CORP LLC" in text  # who it is stays: one line
    assert "ISO 27001" not in text and "W91-0001" not in text  # what its files and awards say is looked up
    # A note alone is also something to read; a scan nobody could read is not.
    assert "The company holds a note from your own team." in team_text([_sub(notes="Good on Army work.")])
    assert "No files from it" in team_text([_sub()], {"s1": [{"name": "Scan.pdf", "chars": 0}]})


def test_a_hundred_subcontractors_stay_a_short_list():
    subs = [_sub(id=f"s{i}", name=f"Company {i}", sam=_SAM, awards=[_AWARD] * 5, profile=_FACTS) for i in range(100)]
    docs = {f"s{i}": [{"name": "Capability.pdf", "chars": 50000}] for i in range(0, 100, 2)}
    text = team_text(subs, docs)
    assert all(f"- Company {i}:" in text for i in range(100))
    assert "W91-0001" not in text  # awards are looked up past a dozen subcontractors
    assert "USAspending records 5 prime contract(s) awarded to it" in text
    assert len(text) < 60_000


class _Store:
    def __init__(self, subs, docs):
        self.subs, self.docs = subs, docs

    def list(self, org, opp):
        return self.subs if opp == "opp" else []

    def list_docs(self, org, opp, sub_id, with_text=False):
        return [d if with_text else {k: v for k, v in d.items() if k != "text"} for d in self.docs.get(sub_id, [])]


def _tools(monkeypatch, subs, docs, seen=None):
    import client.subcontractor_store as cs
    from utils.team import subcontractor_tools

    monkeypatch.setattr(cs, "get_subcontractor_store", lambda: _Store(subs, docs))
    return subcontractor_tools("org", "opp", (lambda k, w, n: seen.append((k, w, n))) if seen is not None else None)


def test_a_bid_without_subcontractors_gets_no_lookup_tools(monkeypatch):
    import client.subcontractor_store as cs
    from utils.team import subcontractor_tools

    monkeypatch.setattr(cs, "get_subcontractor_store", lambda: _Store([], {}))
    assert subcontractor_tools("org", "opp") == [] and subcontractor_tools("org", "") == []


def test_the_writer_looks_one_subcontractor_up_and_reads_its_file(monkeypatch):
    import json

    seen = []
    subs = [_sub(sam=_SAM, awards=[_AWARD], profile=_FACTS, notes="Strong on Army help desks."),
            _sub(id="s2", name="Orbit Labs", work="")]
    docs = {"s1": [{"name": "Capability.pdf", "chars": 70000, "text": "A" * 60000 + "B" * 10000},
                   {"name": "Scan.pdf", "chars": 0, "read_note": "Couldn't read any text in this file."}]}
    info, read = _tools(monkeypatch, subs, docs, seen)
    got = json.loads(info("  acme   CORP "))
    assert got["note_from_your_own_team"] == "Strong on Army help desks."
    assert got["sam_gov"]["uei"] == "ABCDEF123456" and got["usaspending_prime_contracts"][0]["award_id"] == "W91-0001"
    assert [f["text"] for f in got["facts_checked_against_its_files"]] == ["Holds ISO 27001."]
    assert got["files"] == [{"file": "Capability.pdf", "characters": 70000}]
    assert got["files_that_could_not_be_read"][0]["file"] == "Scan.pdf"
    assert "text" not in json.dumps(got["files"])
    # A company with nothing held says so, in words the writer can't read as licence to invent.
    assert json.loads(info("Orbit"))["what_is_known"].startswith("only the government records")
    first = read("Acme Corp", "capability.pdf")
    assert first.startswith("A" * 100) and first.endswith("[more: call again with start=60000]")
    assert read("Acme Corp", "Capability.pdf", 60000) == "B" * 10000
    assert read("Acme Corp", "Scan.pdf").startswith("No such file for this subcontractor. Its files: Capability.pdf")
    assert info("Nobody Inc").startswith("No one subcontractor on this bid matches that name. They are: Acme Corp; Orbit Labs")
    assert seen[0] == ("subcontractor", "Acme Corp", 1) and ("subcontractor_file", "Capability.pdf (Acme Corp)", None) in seen


def test_a_file_in_a_subcontractors_folder_is_never_on_our_own_shelves():
    from client.library_store import KEPT_FROM_AGENTS, OUTPUT, SUBCONTRACTOR, shelf_of

    bids = {"FA1 - Desk"}
    assert shelf_of("Site/Docs/Collecct Bids/FA1 - Desk/Subcontractors/Acme Corp/Capability.pdf", bids) == (SUBCONTRACTOR, "Acme Corp")
    assert shelf_of("FA1 - Desk/Subcontractors/Acme Corp/Resumes/Dana.docx", bids) == (SUBCONTRACTOR, "Acme Corp")
    assert shelf_of("Collecct Bids/FA1 - Desk/Response/Technical.docx", bids) == (OUTPUT, None)
    assert shelf_of("Collecct Bids/FA1 - Desk/Subcontractors/loose file.pdf", bids) == (OUTPUT, None)
    assert shelf_of("Company Library/Subcontractors/Acme Corp/x.pdf", bids) == (None, None)
    assert set(KEPT_FROM_AGENTS) == {OUTPUT, SUBCONTRACTOR}


def test_a_fact_is_kept_only_when_its_quote_is_in_the_file_it_names():
    from agent.subcontractor_profile import Fact, Profile, prove

    docs = [{"name": "Capability.pdf", "text": "Acme is certified to ISO 27001\nsince 2021. We ran the Army help desk."},
            {"name": "Resume.docx", "text": "Dana Lee, Program Manager, PMP."}]
    p = Profile(summary="s", facts=[
        Fact(kind="certification", text="ISO 27001.", file="Capability.pdf", quote="certified to ISO 27001 since 2021"),
        Fact(kind="past_contract", text="Navy help desk.", file="Capability.pdf", quote="We ran the Navy help desk"),
        Fact(kind="person", text="Dana Lee is PM.", file="Capability.pdf", quote="Dana Lee, Program Manager, PMP"),
        Fact(kind="person", text="Dana Lee is PM.", file="Resume.docx", quote="Dana Lee, Program Manager, PMP."),
        Fact(kind="fact", text="Short quote.", file="Resume.docx", quote="Dana Lee"),
        Fact(kind="fact", text="No such file.", file="Other.pdf", quote="certified to ISO 27001 since 2021")])
    assert prove(p, docs) == 4
    assert [(f.text, f.file, f.verified) for f in p.facts] == [("ISO 27001.", "Capability.pdf", True),
                                                               ("Dana Lee is PM.", "Resume.docx", True)]


def test_a_company_is_only_looked_up_once_someone_says_which_one_it_is(monkeypatch):
    from tasks import subcontractor_tasks as t
    from utils import sam_gov, usaspending

    monkeypatch.setattr(sam_gov, "search_entities", lambda name: [{"uei": "AAAAAAAAAAAA"}, {"uei": "BBBBBBBBBBBB"}])
    monkeypatch.setattr(sam_gov, "entity_cached", lambda uei: (_ for _ in ()).throw(AssertionError("not yet")))
    got = t.look_up({"id": "s1", "name": "Acme"})
    assert len(got["sam_matches"]) == 2 and got["sam"] is None and got["awards"] == []

    monkeypatch.setattr(sam_gov, "entity_cached", lambda uei: {"legal_business_name": "ACME", "uei": uei, "naics": ["541512"], "secret": 1})
    monkeypatch.setattr(usaspending, "past_awards", lambda uei, max_pages=1: [{"award_id": f"A{i}", "key": "k"} for i in range(20)])
    got = t.look_up({"id": "s1", "name": "Acme", "uei": "aaaaaaaaaaaa"})
    assert got["sam"]["uei"] == "AAAAAAAAAAAA" and "secret" not in got["sam"] and got["sam_matches"] == []
    assert len(got["awards"]) == 8 and "key" not in got["awards"][0]

    monkeypatch.setattr(sam_gov, "entity_cached", lambda uei: (_ for _ in ()).throw(RuntimeError("https://api.sam.gov?api_key=SECRET")))
    assert "SECRET" not in str(t.look_up({"id": "s1", "name": "Acme", "uei": "AAAAAAAAAAAA"}))


def test_a_uei_is_checked_before_it_is_saved():
    assert _clean(SubIn(uei=" abcdef 123456 "), []) == {"uei": "ABCDEF123456"}
    assert _clean(SubIn(uei=""), []) == {"uei": ""}
    with pytest.raises(HTTPException):
        _clean(SubIn(uei="12345"), [])
