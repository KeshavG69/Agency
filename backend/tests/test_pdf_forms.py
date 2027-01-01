"""A form the government supplies as a PDF is handed back as that PDF, with only the company's
blocks typed in. It is never retyped as a Word table, never signed, and never given a placeholder."""
import io

from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject

from utils import pdf_forms


def _form(pages: int = 2) -> bytes:
    """A two-page PDF with a contractor block, a government-filled block and a signature on page 1."""
    w = PdfWriter()
    fields = ArrayObject()
    for n in range(pages):
        page = w.add_blank_page(612, 792)
        if n:
            continue
        annots = ArrayObject()
        for name, kind, value, top in (("ContractorNameAdd", "/Tx", None, 600), ("SolNo", "/Tx", "N0017327R0002", 560),
                                       ("ContSignature", "/Sig", None, 200)):
            d = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject(kind), NameObject("/T"): TextStringObject(name),
                NameObject("/Rect"): ArrayObject(FloatObject(v) for v in (50, top, 300, top + 30)),
                NameObject("/F"): NumberObject(4), NameObject("/P"): page.indirect_reference})
            if value:
                d[NameObject("/V")] = TextStringObject(value)
            ref = w._add_object(d)
            annots.append(ref)
            fields.append(ref)
        page[NameObject("/Annots")] = annots
    w._root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): fields})
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def _values(data: bytes) -> dict:
    return {f["name"]: f["value"] for f in pdf_forms.fields(data)}


def test_the_forms_fields_are_listed_with_what_the_government_typed():
    found = pdf_forms.fields(_form())
    assert [(f["name"], f["kind"], f["page"]) for f in found] == [
        ("ContractorNameAdd", "text", 1), ("SolNo", "text", 1), ("ContSignature", "signature", 1)]
    assert _values(_form())["SolNo"] == "N0017327R0002"
    assert pdf_forms.page_count(_form()) == 2


def test_only_the_companys_block_is_written_and_the_rest_is_kept():
    out, report = pdf_forms.fill(_form(), {"ContractorNameAdd": "Nexagen Networks, Inc.\n1670 Route 34 North"})
    assert report["filled"] == ["ContractorNameAdd"] and report["fillable"] and report["pages"] == 2
    got = _values(out)
    assert got["ContractorNameAdd"].startswith("Nexagen Networks, Inc.")
    assert got["SolNo"] == "N0017327R0002"   # the government's own entry is untouched
    assert got["ContSignature"] == ""


def test_a_signature_and_a_placeholder_are_never_typed_in():
    out, report = pdf_forms.fill(_form(), {"ContSignature": "A. Signer", "ContractorNameAdd": "[Insert name]",
                                           "NoSuchField": "x"})
    assert report["filled"] == []
    assert set(report["skipped"]) == {"ContSignature", "ContractorNameAdd"}
    assert report["unknown"] == ["NoSuchField"]
    assert _values(out)["ContractorNameAdd"] == "" and _values(out)["ContSignature"] == ""


def test_only_the_forms_pages_can_be_kept():
    out, report = pdf_forms.fill(_form(pages=5), {"ContractorNameAdd": "Nexagen"}, pages="1")
    assert report["pages"] == 1 and pdf_forms.page_count(out) == 1
    assert _values(out)["ContractorNameAdd"] == "Nexagen"


def test_a_pdf_with_no_fields_is_handed_back_as_it_is():
    w = PdfWriter()
    w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    out, report = pdf_forms.fill(buf.getvalue(), {"Anything": "x"})
    assert not report["fillable"] and report["filled"] == [] and report["unknown"] == ["Anything"]
    assert pdf_forms.page_count(out) == 1 and pdf_forms.fields(out) == []


def test_each_form_is_kept_as_its_own_file_under_the_governments_name(tmp_path, monkeypatch):
    import agent.document_writer as dw

    monkeypatch.setattr(dw, "_bid_files", lambda opp: [{"name": "Amendment 0001 SF 30.pdf", "data": _form()},
                                                       {"name": "Amendment 0002 SF 30.pdf", "data": _form(pages=5)},
                                                       {"name": "Resume Template.docx", "data": b"docx"}])
    steps, forms = [], {}
    _, _, list_fields, fill_form, *_ = dw.bid_tools({"id": "x"}, tmp_path, lambda *a: steps.append(a[1]), forms=forms)
    listing = list_fields("0001 SF 30")
    assert "ContractorNameAdd" in listing and "signature" in listing and "N0017327R0002" in listing
    said = fill_form("Amendment 0001 SF 30.pdf", {"ContractorNameAdd": "Nexagen Networks, Inc.", "ContSignature": "me"})
    assert "Amendment 0001 SF 30.pdf" in said and "ContractorNameAdd" in said and "ContSignature" in said
    fill_form("Amendment 0002 SF 30.pdf", {"ContractorNameAdd": "Nexagen Networks, Inc."})

    # two forms, two files, each under the name it arrived with and with every page it arrived with
    assert list(forms) == ["Amendment 0001 SF 30.pdf", "Amendment 0002 SF 30.pdf"]
    assert [pdf_forms.page_count(b) for b in forms.values()] == [2, 5]
    assert all(_values(b)["ContractorNameAdd"] == "Nexagen Networks, Inc." for b in forms.values())
    assert all(set(_values(b)) == {"ContractorNameAdd", "SolNo", "ContSignature"} for b in forms.values())  # no renamed fields
    assert not (tmp_path / "output.pdf").exists()            # nothing merged, nothing to merge into
    assert "not a PDF" in fill_form("Resume Template.docx", {}) and len(forms) == 2


def test_two_amendments_are_saved_as_two_files_never_one(monkeypatch):
    import tasks.proposal_tasks as pt
    from utils import bid_files

    saved, edits, said = [], {}, []

    class Store:
        def edit_item(self, org, opp, item_id, fields):
            edits.update(fields)

    monkeypatch.setattr(pt, "get_requirements_store", lambda: Store())
    monkeypatch.setattr(bid_files, "save", lambda org, opp, name, content, sub: saved.append((name, len(content), sub)) or
                        {"edit_url": f"u/{name}", "sharepoint_url": f"u/{name}", "sharepoint_item_id": name, "drive_id": "d"})
    monkeypatch.setattr(bid_files, "record", lambda opp, agent, kind, name, sv, previous=None: previous or f"doc-{name[:14]}")
    item = {"id": "i1", "title": "Solicitation Amendment Acknowledgments (SF 30)", "files": [
        {"id": "old", "title": "Solicitation Amendment Acknowledgments (SF 30).pdf", "generated": True},
        {"id": "signed", "title": "signed copy.pdf"}]}
    row = {"items": [item, {"id": "i2", "files": [{"title": "Other.pdf"}]}]}
    gaps: list[str] = ["Amendment 0001 file, Block 15A: name and title of signer."]
    out = pt._save_forms("org", "opp", "i1", row, item,
                         [("Amendment 0001 SF 30.pdf", _form()), ("Amendment 0002 SF 30.pdf", _form(pages=5))],
                         gaps, True, lambda kind, text: said.append(text))

    assert out["forms"] == 2
    assert [n for n, _, _ in saved] == ["Amendment 0001 SF 30.pdf", "Amendment 0002 SF 30.pdf"]
    titles = [f["title"] for f in edits["files"]]
    assert titles == ["signed copy.pdf", "Amendment 0001 SF 30.pdf", "Amendment 0002 SF 30.pdf"]  # a person's upload stays
    assert edits["pages"] == 7 and edits["gen_status"] == "written"
    assert any("Earlier copies" in g and "Acknowledgments (SF 30).pdf" in g for g in edits["gaps"])  # the merged one is named


def _flat(pages: int = 3) -> bytes:
    """A flat print: words on the page, nothing to type into."""
    import io

    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 400))
    for n in range(pages):
        c.setFont("Helvetica", 10)
        c.drawString(100, 300, f"Unit Price page{n + 1} $")
        c.showPage()
    c.save()
    return buf.getvalue()


def test_a_flat_page_is_written_on_and_cut_to_the_pages_that_are_the_form():
    flat = _flat()
    found = pdf_forms.words(flat, 2)
    dollar = next(w for w in found["words"] if w["text"] == "$")
    assert found["width"] == 600 and 90 < dollar["top"] < 110  # measured from the TOP of the page
    out = pdf_forms.write_on(flat, [{"page": 2, "x": dollar["x1"] + 3, "y": dollar["bottom"] - 1, "text": "44.56"}], [2])
    assert pdf_forms.page_count(out) == 1
    after = pdf_forms.words(out, 1)["words"]
    price = next(w for w in after if w["text"] == "44.56")
    assert "page2" in [w["text"] for w in after]            # the government's print is still there
    assert price["x0"] > dollar["x1"] and abs(price["bottom"] - dollar["bottom"]) < 4  # beside its $, same line
