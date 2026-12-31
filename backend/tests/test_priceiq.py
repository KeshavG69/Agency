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


def test_priceiq_is_sent_the_files_the_build_named_and_nobody_picks_them():
    from tasks.pricing_tasks import pricing_text

    text = ("===== FILE: RFP Amendment 2.pdf =====\nSection L instructions\n\n"
            "===== FILE: Attachment 1 Statement of Work v1.7.pdf =====\nTask 1: run the watch floor\n\n"
            "===== FILE: Attachment 3 Labor Categories.xlsx =====\nSenior Analyst, 1,920 hours\n\n"
            "===== OTHER FILES IN THE PACKAGE (not read) =====\nrecording.mp4")
    sent, names = pricing_text(text, ["attachment 1 statement of work v1.7.pdf", "Attachment 3 Labor Categories.xlsx",
                                      "A file that is not there.pdf"])
    assert names == ["Attachment 1 Statement of Work v1.7.pdf", "Attachment 3 Labor Categories.xlsx"]
    assert "run the watch floor" in sent and "1,920 hours" in sent
    assert "Section L" not in sent and "recording.mp4" not in sent


def test_with_no_choice_everything_read_is_sent():
    from tasks.pricing_tasks import pricing_text

    text = "===== FILE: RFP.pdf =====\nthe whole thing\n\n===== FILE: SOW.pdf =====\nthe work"
    for wanted in (None, [], ["no such file.pdf"]):
        sent, names = pricing_text(text, wanted)
        assert sent == text and names == ["RFP.pdf", "SOW.pdf"]


def test_a_build_prices_one_line_and_never_prices_a_bid_twice():
    from tasks.pricing_tasks import line_to_price

    later = {"id": "a", "production": "price", "due_now": False}
    now = {"id": "b", "production": "price", "due_now": True}
    doc = {"id": "c", "production": "write", "due_now": True}
    assert line_to_price([doc, later, now])["id"] == "b"      # the round due now
    assert line_to_price([doc, later])["id"] == "a"           # else the first price line
    assert line_to_price([doc]) is None                        # nothing to price
    for status in ("queued", "pricing", "priced", "failed"):   # a rebuild is never a second charge
        assert line_to_price([later, {**now, "pricing": {"status": status}}]) is None
    assert line_to_price([{**now, "replaced_by_package": True}]) is None


def test_no_priceiq_connection_means_the_build_just_writes(monkeypatch):
    from client import priceiq
    from tasks import pricing_tasks

    monkeypatch.setattr(priceiq, "connection", lambda org: {"connected": False})
    assert pricing_tasks.price_with_build("org", "opp", "a@b.c") is None
    monkeypatch.setattr(priceiq, "connection", lambda org: (_ for _ in ()).throw(RuntimeError("down")))
    assert pricing_tasks.price_with_build("org", "opp", "a@b.c") is None


def test_the_cost_shown_is_the_proposal_plus_the_advanced_analysis(monkeypatch):
    from client import priceiq

    class R:
        def __init__(self, body): self._b = body
        def json(self): return self._b

    monkeypatch.setattr(priceiq, "_key", lambda org: "piq_x")
    both = {"can_create_proposals": True, "has_payment_method": True, "free_proposal_available": False,
            "basic_price_cents": 10000, "advanced_price_cents": 25000}
    monkeypatch.setattr(priceiq, "_call", lambda *a, **k: R(both))
    q = priceiq.quote("org")
    assert q["price_usd"] == 350.0 and q["basic_usd"] == 100.0 and q["advanced_usd"] == 250.0

    monkeypatch.setattr(priceiq, "_call", lambda *a, **k: R({**both, "advanced_price_cents": None}))
    assert priceiq.quote("org")["price_usd"] == 100.0          # an older PriceIQ: no advanced step

    monkeypatch.setattr(priceiq, "_call", lambda *a, **k: R({**both, "free_proposal_available": True}))
    q = priceiq.quote("org")
    assert q["free"] and q["price_usd"] is None and q["advanced_usd"] is None


def test_advanced_analysis_is_bought_before_the_workbook_and_a_declined_card_is_said_plainly(monkeypatch):
    import pytest
    from client import priceiq

    class R:
        def __init__(self, code): self.status_code = code

    monkeypatch.setattr(priceiq, "_key", lambda org: "piq_x")
    seen = {}

    def call(method, path, key, **kw):
        seen.update(method=method, path=path, passes=kw.get("passes"))
        return R(seen["code"])

    monkeypatch.setattr(priceiq, "_call", call)
    seen["code"] = 200
    assert priceiq.advanced("org", "p1") is True
    assert seen["method"] == "POST" and seen["path"] == "/api/proposals/p1/advanced"
    for code in (403, 404, 405):                                # an older PriceIQ has no such route
        seen["code"] = code
        assert priceiq.advanced("org", "p1") is False
    seen["code"] = 402
    with pytest.raises(priceiq.PriceIQError) as e:
        priceiq.advanced("org", "p1")
    assert str(e.value) == priceiq.ADVANCED_UNPAID


def test_advanced_names_the_subcontractors(monkeypatch):
    from client import priceiq

    seen = {}

    class R:
        status_code = 200

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    def call(method, path, key, **kw):
        seen.update(kw)
        return R(seen.pop("answer"))

    monkeypatch.setattr(priceiq, "_call", call)
    monkeypatch.setattr(priceiq, "_key", lambda org: "piq_x")
    seen["answer"] = {"advanced": True, "subcontractors": ["Acme Corp", "Orbit Labs"]}
    got = priceiq.advanced_result("org", "p1", ["Acme Corp", " ", "Orbit Labs"])
    assert seen["json"] == {"subcontractors": [{"name": "Acme Corp"}, {"name": "Orbit Labs"}]}
    assert got == {"ok": True, "subcontractors": ["Acme Corp", "Orbit Labs"]}
    # A PriceIQ from before it took subcontractors answers without them: say so, don't pretend.
    seen["answer"] = {"advanced": True}
    assert priceiq.advanced_result("org", "p1", ["Acme Corp"]) == {"ok": True, "subcontractors": None}
    # No subcontractor: nothing is sent, exactly as before.
    seen.pop("json")
    seen["answer"] = {"advanced": True}
    priceiq.advanced_result("org", "p1", [])
    assert "json" not in seen
