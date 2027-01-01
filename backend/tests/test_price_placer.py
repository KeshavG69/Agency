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
