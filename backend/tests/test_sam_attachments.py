"""Which SAM.gov attachments are read (utils/sam_documents.py)."""
from utils.sam_documents import select_attachments


def att(name, rid, posted="2026-12-02T10:00:00"):
    return {"name": name, "resourceId": rid, "type": "file", "size": 100_000, "postedDate": posted,
            "accessLevel": "public", "deletedFlag": "0"}


def picked(names):
    raw = [att(n, str(i)) for i, n in enumerate(names)]
    return {a.name: (a.selected, a.reason) for a in select_attachments(raw)}


def test_amendments_on_sf30_are_read():
    # Selfridge refuse RFQ (2026-12-10): both amendments were dropped as "standard forms".
    got = picked(["Solicitation Amendment W50S8527QA0010002 SF 30.pdf",
                  "Solicitation Amendment W50S8527QA0010001 SF 30.pdf",
                  "Solicitation - W50S8527QA001.pdf", "PWS Refuse and Recycling FY27.pdf"])
    assert all(sel for sel, _ in got.values()), got


def test_solicitation_on_sf1449_is_read():
    got = picked(["SF1449 W912DY-27-Q-0001.pdf", "Amendment 0001.pdf"])
    assert got["SF1449 W912DY-27-Q-0001.pdf"][0] and got["Amendment 0001.pdf"][0]


def test_real_boilerplate_is_still_dropped():
    got = picked(["Section I Clauses.pdf", "Past Performance Questionnaire.docx", "SF 330 Part II.pdf",
                  "PWS.pdf"])
    assert got["PWS.pdf"][0]
    assert not got["Section I Clauses.pdf"][0]
    assert not got["Past Performance Questionnaire.docx"][0]
    assert not got["SF 330 Part II.pdf"][0]


def test_notice_page_is_the_solicitation_when_nothing_is_attached(monkeypatch):
    """Some notices write everything on the SAM.gov page and attach nothing: that page is read."""
    import utils.sam_documents as sd

    monkeypatch.setattr(sd, "notice_description", lambda nid: "Proposals due 8 January. Submit to the CO.")
    docs = sd.fetch_solicitation_documents("abc", raw=[])
    assert "Proposals due 8 January" in docs.text
    assert sd.NOTICE_HEADING in docs.text
    assert docs.error is None


def test_no_page_and_no_attachments_still_reports_nothing(monkeypatch):
    import utils.sam_documents as sd

    monkeypatch.setattr(sd, "notice_description", lambda nid: "")
    docs = sd.fetch_solicitation_documents("abc", raw=[])
    assert docs.text == "" and docs.error == "no attachments"
