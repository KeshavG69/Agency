"""The whole-bid package: which documents Collecct writes, which stay the company's, and how the
checklist and the download treat rounds that are not due yet."""
from agent.bid_package import _jobs


def _bid():
    return {"phases": [
        {"order": 1, "name": "Phase I", "due_now": True, "items": [
            {"title": "White Paper", "production": "write", "output": "document"},
            {"title": "ROM", "production": "price", "output": "document"},
            {"title": "OCI Form", "production": "sign", "output": "form"},
            {"title": "AI Certification", "production": "sign", "output": "document"},
            {"title": "Receipt Email", "production": "write", "output": "email"},
            {"title": "Facility Clearance Letter", "production": "provide", "output": "document"}]},
        {"order": 2, "name": "Phase II", "due_now": False, "items": [
            {"title": "Pitch", "production": "write", "output": "slides"}]},
    ]}


def test_only_what_collecct_can_honestly_write_becomes_a_job():
    jobs, theirs = _jobs(_bid())
    titles = [j["item"]["title"] for j in jobs]
    assert titles == ["White Paper", "OCI Form", "Pitch", "Pitch - Question and Answer Preparation"]
    assert any(t.startswith("PRICE") and "ROM" in t for t in theirs)
    assert any(t.startswith("SIGN OR ATTEST") and "AI Certification" in t for t in theirs)
    assert any(t.startswith("PROVIDE") for t in theirs) and any(t.startswith("SEND") for t in theirs)


def test_a_form_to_sign_is_drafted_but_stays_the_companys_to_answer():
    jobs, theirs = _jobs(_bid())
    form = next(j for j in jobs if j["item"]["title"] == "OCI Form")
    assert form["draft_only"] is True
    assert any(t.startswith("COMPLETE AND SIGN") and "OCI Form" in t for t in theirs)


def test_a_pitch_is_slides_with_question_preparation_beside_it():
    jobs, _ = _jobs(_bid())
    pitch, prep = jobs[2], jobs[3]
    assert pitch["output"] == "output.pptx" and prep["output"] == "output.docx"
    assert prep["phase"]["name"] == "Phase II" and "not for submission" in prep["item"]["detail"]


class _FakeReqStore:
    """sync_package against an in-memory row."""

    def __init__(self, items):
        from client.requirements_store import RequirementsStore

        self.row = {"items": items}
        self.sync = RequirementsStore.sync_package.__get__(self)

    def get(self, org, opp):
        return self.row

    def _update(self, org, opp, update):
        self.row = {**self.row, **update["$set"]}
        return self.row


def test_sync_keeps_an_existing_items_work_and_adds_later_rounds(monkeypatch):
    import utils.requirement_match as rm

    monkeypatch.setattr(rm, "_ask_jev", lambda *a, **k: {}, raising=False)
    old = {"id": "a1", "title": "White Paper", "kind": "volume", "done": True, "files": [{"id": "f"}]}
    store = _FakeReqStore([old])
    row = store.sync("org", "opp", [
        {"title": "White Paper", "kind": "volume", "production": "write", "detail": "", "phase": "Phase I",
         "phase_order": 1, "due_now": True, "output": "document", "needs_restricted": False},
        {"title": "Pitch", "kind": "other", "production": "write", "detail": "", "phase": "Phase II",
         "phase_order": 2, "due_now": False, "output": "slides", "needs_restricted": False}])
    first, second = row["items"]
    assert first["id"] == "a1" and first["done"] and first["files"] and first["phase"] == "Phase I"
    assert second["phase"] == "Phase II" and second["due_now"] is False and second["added_by_package"]
    assert second["output"] == "slides" and second["id"] != "a1"


def test_the_download_has_round_folders_and_the_email_only_what_is_due(monkeypatch):
    import routers.requirements as rr

    class Crm:
        def get_document(self, i):
            return {"sharepoint_item_id": i}

        def documents_by_id(self, ids):
            return {str(i): d for i in ids if (d := self.get_document(i))}

    monkeypatch.setattr(rr, "get_crm_store", lambda: Crm())
    from utils import bid_files

    monkeypatch.setattr(bid_files, "read", lambda org, doc: b"x")
    monkeypatch.setattr(rr, "clean_file", lambda name, content: content, raising=False)
    import utils.scrub

    monkeypatch.setattr(utils.scrub, "clean_file", lambda name, content: content)
    row = {"items": [
        {"title": "White Paper", "phase": "Phase I", "phase_order": 1, "due_now": True,
         "files": [{"id": "1", "title": "wp.docx"}]},
        {"title": "Pitch", "phase": "Phase II", "phase_order": 2, "due_now": False,
         "files": [{"id": "2", "title": "pitch.pptx"}]}]}
    due = [n for n, _ in rr._package_files("org", "opp", row)]
    everything = [n for n, _ in rr._package_files("org", "opp", row, due_only=False, folders=True)]
    assert due == ["wp.docx"]
    assert everything == ["Phase 1 - Submit now/wp.docx", "Phase 2 - Prepared for later/pitch.pptx"]


def test_only_disqualifying_findings_and_clashes_send_a_document_back():
    from agent.bid_package import _fix_notes

    results = [{"ok": True, "order": 1, "title": "Phase I White Paper", "file": "P1/01_Phase_I_White_Paper.docx"},
               {"ok": True, "order": 3, "title": "Staffing Plan", "file": "P3/02_Staffing_Plan.docx"}]
    grades = [{"judgement": {"flags": [
        {"kind": "promise_for_others", "document": "Phase I White Paper", "quote": "the COR attends", "why": "binds the COR"},
        {"kind": "unsupported_claim", "document": "Phase I White Paper", "quote": "best in class", "why": "no basis"}]}}]
    clashes = [{"what": "number of leads", "first": "02_Staffing_Plan.docx", "first_quote": "Five leads",
                "second": "master plan", "second_quote": "four leads"}]
    notes = _fix_notes(results, grades, clashes)
    assert len(notes[0]) == 1 and "the COR attends" in notes[0][0]   # the unsupported claim is for people
    assert len(notes[1]) == 1 and "Five leads" in notes[1][0] and "master plan" in notes[1][0]
    assert _fix_notes(results, [{"judgement": {"flags": []}}], []) == {}


def test_a_product_is_in_the_offer_only_when_it_fits_and_the_library_backs_it(monkeypatch):
    import agent.master_plan as mp
    import client.library_store as ls

    class Lib:
        def source_text(self, org, file_id):
            return "OrionHub runs applications and infrastructure through one pipeline engine."

    monkeypatch.setattr(ls, "get_library_store", lambda: Lib())
    src = lambda q: mp.Sourced(text="x", file_id="f1", quote=q)  # noqa: E731
    plan = mp.MasterPlan(offer="o", themes=[], areas=[], innovations=[], targets=[], products=[
        mp.Product(name="OrionHub", does="pipelines", fits=True, requirement="a common development environment",
                   role="the CDE", source=src("runs applications and infrastructure through one pipeline engine")),
        mp.Product(name="Invented", does="magic", fits=True, requirement="r", role="x", source=src("not in the file")),
        mp.Product(name="HelpDeskIQ", does="tickets", fits=False, why_not="the bid has no service desk")])
    report = mp._prove(plan, "org")
    text = mp.plan_text(plan)
    assert [p.fits for p in plan.products] == [True, False, False] and "product: Invented" in report["dropped"]
    assert "OrionHub [proposed]" in text.split("DO NOT FIT")[0] and "HelpDeskIQ" in text.split("DO NOT FIT")[1]
    assert "OrionHub" not in text.split("DO NOT FIT")[1].split("INNOVATION")[0]


# ---- what a second build keeps ---------------------------------------------------------------

def _item(id_, status="written", detail="d", generated=True):
    return {"id": id_, "title": id_, "detail": detail, "phase": "Phase 1", "gen_status": status,
            "files": [{"id": "f", "generated": True}] if generated else []}


def test_the_plan_is_kept_while_the_solicitation_is_the_same():
    from tasks.package_tasks import plan_kept
    prev = {"source_hash": "s1", "bid": {"phases": []}, "plan": {"offer": "x"}}
    assert plan_kept(prev, "s1", False)
    assert not plan_kept(prev, "s2", False)          # an amendment changed the text
    assert not plan_kept(prev, "s1", True)           # rebuild everything
    assert not plan_kept({"source_hash": "s1"}, "s1", False)  # nothing stored yet


def test_only_changed_documents_are_written_again():
    from tasks.package_tasks import item_mark, to_write
    a, b, c, d = _item("a"), _item("b"), _item("c", status="failed"), _item("d", generated=False)
    written = {i["id"]: item_mark(i, "plan1") for i in (a, b, c, d)}
    b["detail"] = "the requirement was re-read and changed"
    assert to_write([a, b, c, d], written, "plan1", False) == ["b", "c", "d"]
    assert to_write([a], written, "plan2", False) == ["a"]     # a new plan rewrites it
    assert to_write([a], {}, "plan1", False) == ["a"]          # never written by a package
    assert to_write([a, b], written, "plan1", True) == ["a", "b"]


# ---- every file of an over-long package is read ---------------------------------------------

def test_short_files_are_never_pushed_out_by_a_long_one(monkeypatch):
    import utils.solicitation_files as sf
    files = [("Attachment 1 - Model Agreement.docx", "agreement text. " * 8000),      # ~128,000 characters
             ("Attachment 1g Deliverables.docx", "deliverable. " * 2500),
             ("Attachment 2 Personnel and Facilities Template.docx", "Name: ____ Clearance: ____ " * 45),
             ("Attachment 3 Key Personnel Resume Template.docx", "Full Name: ____ " * 45)]
    monkeypatch.setattr(sf, "_sam_files", lambda notice_id, result: files)
    monkeypatch.setattr(sf.settings, "SOLICITATION_READ_CHARS", 100000)
    got = sf.gather_files({"id": "x", "notice_id": "n"})
    small = got.fitted(40000)              # the same files, cut down for a smaller model
    assert len(small) < 40000 + 600 and all(name in small for name, _ in files)
    assert got.fitted(10 ** 9) == got.text
    assert len(got.read) == 4 and not got.not_read and got.truncated
    assert sum(len(t) for _, t in files) > 100000
    for name, text in files[1:]:
        assert text in got.text            # the short ones are whole
    assert len(got.text) < 100000 + 600    # only the file headings are on top of the cap


def test_long_files_share_what_the_short_ones_leave():
    from utils.solicitation_files import _focus, _shares
    assert _shares([10, 20, 500, 900], 430) == 200        # 400 left for the two long files
    assert _shares([10, 20, 30], 100) == 100              # everything fits
    text = ("filler " * 3000) + "Section L instructions to offerors " + ("filler " * 3000)
    assert len(_focus(text, 9000)) <= 9000                 # the gap marks are counted


def test_what_the_company_prices_or_attaches_gets_a_checklist_line_in_every_round():
    # PeopleSoft O&M (2026-12-24): price was due only in Phase II, the checklist had no price
    # line, and "Price with PriceIQ" had nowhere to appear.
    from agent.bid_package import company_lines

    lines = company_lines(_bid())
    assert [(x["title"], x["production"], x["phase"]) for x in lines] == [
        ("ROM", "price", "Phase I"), ("Facility Clearance Letter", "provide", "Phase I")]
    assert all(x["due_now"] for x in lines)


def test_a_row_paired_with_a_package_document_becomes_that_document(monkeypatch):
    """The first reading listed the whole volume; the package writes its two parts separately. The
    row paired with one part must be that part, or the whole volume is written there and the other
    part is written twice."""
    import client.jev as jev

    monkeypatch.setattr(jev, "decide", lambda state, questions: {
        "new_1": {"choice": "earlier_1", "probabilities": {"earlier_1": 0.95}},
        "new_2": {"choice": "none", "probabilities": {"none": 0.9}}})
    old = {"id": "v1", "title": "Volume I - Non-Cost/Price Quote", "kind": "volume", "production": "write",
           "detail": "Past Performance and Management Approach", "page_limit": "15 pages max",
           "done": True, "files": [{"id": "f"}]}
    part = {"kind": "volume", "production": "write", "phase": "Step Two", "phase_order": 2, "due_now": False,
            "output": "document", "needs_restricted": False, "page_limit": "Within the 15-page Volume I limit"}
    store = _FakeReqStore([old])
    row = store.sync("org", "opp", [
        {**part, "title": "Volume I - Past Performance narrative", "detail": "Two efforts, relevance, problems"},
        {**part, "title": "Volume I - Management Approach", "detail": "Staffing, training, transition"}])
    first, second = row["items"]
    assert first["id"] == "v1" and first["done"] and first["files"]            # the row's own work is kept
    assert first["title"] == "Volume I - Past Performance narrative"           # but it is the part now
    assert first["detail"] == "Two efforts, relevance, problems" and "Management" not in first["detail"]
    assert first["page_limit"] == "Within the 15-page Volume I limit"
    assert second["title"] == "Volume I - Management Approach" and second["id"] != "v1"
