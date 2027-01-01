"""The government's own Word/Excel file comes back as the government's own file, and PriceIQ's
workbook becomes the working file behind it."""
from pathlib import Path

from agent.document_writer import bid_tools


def _tools(tmp_path: Path, monkeypatch, handed: dict):
    import agent.document_writer as dw

    monkeypatch.setattr(dw, "_bid_files", lambda opp: [
        {"name": "Attachments.zip / Requirements.xlsx", "data": b"blank", "save_as": "Requirements.xlsx"}])
    return {t.__name__: t for t in bid_tools({"id": "x"}, tmp_path, forms=handed)}


def test_a_filled_sheet_is_handed_back_under_the_governments_own_name(tmp_path, monkeypatch):
    handed: dict[str, bytes] = {}
    tools = _tools(tmp_path, monkeypatch, handed)
    (tmp_path / "filled").mkdir()
    (tmp_path / "filled" / "anything.xlsx").write_bytes(b"filled in")
    said = tools["hand_back_government_file"]("Requirements.xlsx", "filled/anything.xlsx")
    assert handed == {"Requirements.xlsx": b"filled in"}
    assert "Requirements.xlsx" in said


def test_nothing_is_handed_back_without_a_filled_copy(tmp_path, monkeypatch):
    handed: dict[str, bytes] = {}
    tools = _tools(tmp_path, monkeypatch, handed)
    assert "no file" in tools["hand_back_government_file"]("Requirements.xlsx", "filled/missing.xlsx").lower()
    assert "No such file" in tools["hand_back_government_file"]("Other.xlsx", "filled/missing.xlsx")
    assert handed == {}


def test_the_working_file_is_not_sent(monkeypatch):
    import routers.requirements as rq

    class Crm:
        def documents_by_id(self, ids):
            return {i: {"sharepoint_item_id": i, "drive_id": "d"} for i in ids}

    monkeypatch.setattr(rq, "get_crm_store", lambda: Crm())
    import utils.bid_files as bf
    import utils.scrub as scrub

    monkeypatch.setattr(bf, "read", lambda org, doc: b"x")
    monkeypatch.setattr(scrub, "clean_file", lambda name, content: content)
    row = {"items": [{"id": "1", "production": "price", "files": [
        {"id": "a", "title": "PriceIQ pricing.xlsx", "working": True},
        {"id": "b", "title": "Requirements.xlsx", "placed": True}]}]}
    assert [n for n, _ in rq._package_files("org", "opp", row)] == ["Requirements.xlsx"]
    # the full download still carries both
    assert len(rq._package_files("org", "opp", row, due_only=False)) == 2


def test_each_price_sheet_lands_on_the_line_it_answers(monkeypatch):
    import agent.price_placer as pp
    import tasks.pricing_tasks as pt
    import utils.bid_files as bf
    import utils.scrub as scrub

    row = {"items": [
        {"id": "1", "title": "J.1 Rates", "production": "price", "pricing": {"status": "priced", "total": 5},
         "files": [{"id": "w", "title": "PriceIQ pricing.xlsx"}]},
        {"id": "2", "title": "J.2 Unit Prices", "production": "price", "files": []},
        {"id": "3", "title": "SF 33", "production": "sign", "files": []}]}
    seen = {}

    class Store:
        def get(self, *a): return row
        def source_text(self, *a): return "text"
        def edit_item(self, o, b, i, fields):
            item = next(x for x in row["items"] if x["id"] == i)
            for k, v in fields.items():
                if k.startswith("pricing."): item.setdefault("pricing", {})[k[8:]] = v
                else: item[k] = v

    class Crm:
        def documents_by_id(self, ids): return {"w": {"agent_id": "priceiq"}}
        def get_opportunity(self, *a): return {}

    def place(*a, siblings, **k):
        seen["siblings"] = [s["title"] for s in siblings]
        return {"files": [("J.1.xlsx", b"a"), ("J.2.xlsx", b"b")], "summary": {"for": {"J.2.xlsx": "J.2 Unit Prices"}}}

    monkeypatch.setattr(pt, "get_requirements_store", lambda: Store())
    monkeypatch.setattr(pt, "get_crm_store", lambda: Crm())
    monkeypatch.setattr(pp, "place_price", place)
    monkeypatch.setattr(bf, "read", lambda *a: b"book")
    monkeypatch.setattr(bf, "save", lambda *a: {"edit_url": None})
    monkeypatch.setattr(bf, "record", lambda *a: a[3])
    monkeypatch.setattr(scrub, "clean_file", lambda name, content: content)
    titles = lambda n: [f["title"] for f in row["items"][n]["files"]]  # noqa: E731
    pt.place("o", "b", "1")
    assert seen["siblings"] == ["J.2 Unit Prices", "SF 33"]
    assert titles(0) == ["PriceIQ pricing.xlsx", "J.1.xlsx"] and titles(1) == ["J.2.xlsx"] and titles(2) == []
    pt.place("o", "b", "1")  # again: replaced, never doubled
    assert titles(0) == ["PriceIQ pricing.xlsx", "J.1.xlsx"] and titles(1) == ["J.2.xlsx"]
    pt.forget_placed("o", "b", "1")
    assert titles(0) == ["PriceIQ pricing.xlsx"] and titles(1) == []
