"""A bid reads the newest version of its notice, the files inside zip attachments, and never a
file the agency has withdrawn."""
import io
import zipfile

import utils.sam_documents as sd


class _Reply:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def test_the_newest_version_of_a_notice_is_used(monkeypatch):
    sd._latest.clear()
    history = {"history": [{"opportunityId": "new", "latest": "1", "deleted": "0"},
                           {"opportunityId": "old", "latest": "0", "deleted": "0"}]}
    asked = []

    def get(url, **kw):
        asked.append(url)
        if url.endswith("/history"):
            return _Reply(history)
        return _Reply({"_embedded": {"opportunityAttachmentList": [{"attachments": [{"name": "a.pdf"}]}]}})

    monkeypatch.setattr(sd.httpx, "get", get)
    assert sd.latest_notice_id("old") == "new"
    assert sd.list_attachments("old") == [{"name": "a.pdf"}]
    assert "/new/resources" in asked[-1]
    assert sum(u.endswith("/history") for u in asked) == 1  # remembered for the next reader


def test_a_failed_history_lookup_keeps_the_stored_version(monkeypatch):
    sd._latest.clear()
    monkeypatch.setattr(sd.httpx, "get", lambda url, **kw: _Reply({}, 503))
    assert sd.latest_notice_id("old") == "old"
    assert "old" not in sd._latest  # asked again next time
    assert sd.list_attachments("old") is None  # a failed listing still reads as "unknown"


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_documents_inside_a_zip_are_read_by_name_only():
    data = _zip({"Templates/Volume I.docx": b"one", "../../etc/evil.docx": b"two", "__MACOSX/._x.docx": b"junk",
                 "Templates/~$lock.docx": b"junk", "logo.png": b"png", "Forms/": b"", "A/B/Form.pdf": b"three"})
    # nothing is written to disk, a folder path never survives, and a "../" member is dropped
    assert sd.zip_members(data) == [("Volume I.docx", b"one"), ("Form.pdf", b"three")]


def test_a_broken_zip_reads_as_nothing():
    assert sd.zip_members(b"not a zip") == []


def test_a_withdrawn_file_is_not_offered_to_the_writer(monkeypatch):
    import agent.document_writer as dw

    live = {"type": "file", "name": "Template.docx", "resourceId": "r1", "deletedFlag": "0"}
    gone = {"type": "file", "name": "Old Template.docx", "resourceId": "r2", "deletedFlag": "0",
            "effectiveDeletedDate": "2026-09-02T21:17:33.497+00:00"}  # replaced: its download is a 400
    locked = {"type": "file", "name": "CUI.pdf", "resourceId": "r3", "accessLevel": "controlled"}
    monkeypatch.setattr(sd, "list_attachments", lambda nid: [live, gone, locked])
    assert [f["name"] for f in dw._bid_files({"source": "sam.gov", "notice_id": "n"})] == ["Template.docx"]


def test_a_zip_attachment_is_offered_file_by_file(monkeypatch, tmp_path):
    import agent.document_writer as dw

    att = {"type": "file", "name": "Templates.zip", "resourceId": "r1", "size": 100}
    monkeypatch.setattr(sd, "list_attachments", lambda nid: [att])

    class _Zip:
        content = _zip({"IPTO/Abstract Template.docx": b"docx-bytes"})

        def raise_for_status(self):
            pass

    import httpx
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _Zip())
    opp = {"source": "sam.gov", "notice_id": "n"}
    assert [f["name"] for f in dw._bid_files(opp)] == ["Templates.zip / Abstract Template.docx"]
    _, open_file, *_ = dw.bid_tools(opp, tmp_path)
    open_file("Abstract Template.docx")
    assert (tmp_path / "bid" / "Abstract Template.docx").read_bytes() == b"docx-bytes"
