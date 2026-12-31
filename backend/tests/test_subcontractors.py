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


def test_what_is_known_about_a_subcontractor_names_its_source():
    sub = _sub(
        sam={"legal_business_name": "ACME CORP LLC", "uei": "ABCDEF123456", "cage_code": "1AB23",
             "business_types": ["Woman Owned Small Business"], "naics": ["541512", "541519"]},
        awards=[{"award_id": "W91-0001", "agency": "Department of Defense", "sub_agency": "Department of the Army",
                 "obligated": 1250000.4, "start_date": "2024-01-01", "end_date": "2026-12-31",
                 "description": "HELP  DESK\nSUPPORT"}],
        profile={"facts": [
            {"kind": "certification", "text": "Holds ISO 27001.", "file": "Capability.pdf",
             "quote": "certified to ISO 27001 since 2021", "verified": True},
            {"kind": "fact", "text": "Unproven claim.", "file": "Capability.pdf", "quote": "x", "verified": False}]})
    text = team_text([sub])
    assert "* SAM.gov: registered as ACME CORP LLC; UEI ABCDEF123456; CAGE 1AB23; business types: Woman Owned Small Business; NAICS: 541512, 541519." in text
    assert "* USAspending (prime contract awarded to it): W91-0001, Department of the Army, $1,250,000, 2024-01-01 to 2026-12-31: HELP DESK SUPPORT." in text
    assert '* Its own file "Capability.pdf" (certification): Holds ISO 27001. ["certified to ISO 27001 since 2021"]' in text
    assert "Unproven claim" not in text
    assert "state only what is listed under it here" in text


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
