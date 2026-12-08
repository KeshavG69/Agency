"""A parser crash must not be reported as "no readable text". No real parser needed.

    uv run pytest tests/test_doc_parse_strict.py -q
"""
import pytest

import utils.doc_parse as dp


class Boom:
    def parse(self, *_):
        raise RuntimeError("can't start new thread")


def test_default_swallows_a_crash(tmp_path, monkeypatch):
    f = tmp_path / "a.docx"; f.write_bytes(b"PK\x03\x04 not really")
    monkeypatch.setattr(dp, "_parser", lambda: Boom())
    assert dp.parse_document(str(f), filename="a.docx") is None


def test_strict_raises_so_the_caller_can_retry(tmp_path, monkeypatch):
    f = tmp_path / "a.docx"; f.write_bytes(b"PK\x03\x04 not really")
    monkeypatch.setattr(dp, "_parser", lambda: Boom())
    with pytest.raises(RuntimeError):
        dp.parse_document(str(f), filename="a.docx", strict=True)
