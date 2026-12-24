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


# ---- one copy of each document: the newest version (DHS NCCS 2.0, 2026-12-24) ----------------
# The real file names. Three old versions of the Statement of Work were read in full, used a
# third of the reading budget, and pushed the current SF 1449 and DD254 out.

def versions(rows):
    raw = [att(n, str(i), posted) for i, (n, posted) in enumerate(rows)]
    return {a.name: a.reason for a in select_attachments(raw)}


def test_older_versions_of_a_renamed_document_are_set_aside():
    newest = "Amendment 2 Final Attachment 1 NCCS 2.0 Statement of Work 12-23-2026_v1.7.pdf"
    got = versions([
        (newest, "2026-12-23T10:00:00"),
        ("Final  Attachment 1 NCCS 2.0 Statement of Work 12-14-2026_v1.6_Amendment 1.pdf", "2026-12-15T10:00:00"),
        ("Final Attachment 1 NCCS 2.0 Statement of Work_Updates 12-1-2026_v1.5.pdf", "2026-12-02T10:00:00"),
        ("DRAFT Attachment 1 NCCS SOW.pdf", "2026-09-17T10:00:00"),
    ])
    assert not got[newest].startswith("older")
    assert all(r.startswith("older version") for n, r in got.items() if n != newest), got


def test_a_solicitation_renamed_rfp_is_one_document():
    got = versions([("Amendment 2 NCCS FINAL RFP 12-23-2026.pdf", "2026-12-23T10:00:00"),
                    ("Final Solicitation NCCS 2.0 70RTAC26R00000007_12-1-2026.pdf", "2026-12-02T10:00:00"),
                    ("DRAFT NCCS RFP_9-16-2026.docx", "2026-09-17T10:00:00")])
    assert sum(r.startswith("older version") for r in got.values()) == 2, got


def test_different_attachments_are_never_versions_of_each_other():
    got = versions([("Attachment 1 Statement of Work.pdf", "2026-12-23T10:00:00"),
                    ("Attachment 2 Statement of Work.pdf", "2026-12-02T10:00:00"),
                    ("Exhibit A Labor Rates.pdf", "2026-12-23T10:00:00"),
                    ("Exhibit B Labor Rates.pdf", "2026-12-02T10:00:00")])
    assert not any(r.startswith("older") for r in got.values()), got


def test_files_posted_the_same_day_are_all_kept():
    # one batch: two files that share a name key are two documents
    got = versions([("RFP.pdf", "2026-12-23T10:00:00"), ("RFP Final.pdf", "2026-12-23T11:00:00")])
    assert not any(r.startswith("older") for r in got.values()), got


def test_each_amendments_standard_form_is_kept():
    got = versions([("SF1449_70RTAC26R00000007_Amendment 0002.pdf", "2026-12-23T10:00:00"),
                    ("Amendment 1_SF1449_70RTAC26R00000007_0001.pdf", "2026-12-15T10:00:00"),
                    ("Amendment 0002 SF 30.pdf", "2026-12-23T10:00:00"),
                    ("Amendment 0001 SF 30.pdf", "2026-12-15T10:00:00")])
    assert not any(r.startswith("older") for r in got.values()), got


def test_same_text_under_a_new_name_is_set_aside_but_only_across_days():
    from utils.solicitation_files import set_aside_copies

    body = " ".join(f"requirement {i} the contractor shall deliver item {i} on time" for i in range(900))
    other = " ".join(f"clause {i} unrelated wording about travel and badging {i}" for i in range(900))
    files = [("BAA Amd 3.pdf", body + " new closing date"), ("Announcement original.pdf", body),
             ("Security guide.pdf", other), ("Short form.pdf", "sign here")]
    posted = {"BAA Amd 3.pdf": "2026-12-20", "Announcement original.pdf": "2026-10-01",
              "Security guide.pdf": "2026-10-01", "Short form.pdf": "2026-10-01"}
    kept, aside = set_aside_copies(files, posted)
    assert [n for n, _ in kept] == ["BAA Amd 3.pdf", "Security guide.pdf", "Short form.pdf"]
    assert len(aside) == 1 and aside[0].startswith("Announcement original.pdf")
    # posted together: never compared, both read
    kept, aside = set_aside_copies(files[:2], {"BAA Amd 3.pdf": "2026-12-20", "Announcement original.pdf": "2026-12-20"})
    assert len(kept) == 2 and not aside
