"""A drafted document as the app shows it, read from the REAL file — and one paragraph swapped in it.

The file in SharePoint / Google Drive is the master copy: people edit it there. So the preview is
read from the file as it stands, and a paragraph edit is made in that file, leaving every other
paragraph (including anything a person changed by hand) exactly as it was.

Blocks are the body in document order, paragraphs and tables interleaved, numbered by position:
"b12" is the 13th thing in the body. A person may edit the file between opening the preview and
asking for a change, so an edit names the block AND the text it saw; the block is found again by
that text, and a paragraph that changed is refused rather than overwritten.
"""
from __future__ import annotations

import io
import re

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

from utils.docx_writer import _GAP, _RESPONSE, _runs

_HEADING = re.compile(r"^(Heading|Title)\s*(\d*)", re.I)
_BULLET = re.compile(r"List|Bullet", re.I)
_MIN_WORDS = 4  # a line shorter than this is a label, not a paragraph worth rewriting


class BlockChanged(Exception):
    """The paragraph isn't in the file as the person saw it. The message is written for the user."""


def _spans(text: str) -> list[dict]:
    """Text split into plain spans and review markers ([NEEDS: …], [CHECK: …])."""
    out = []
    for piece in _GAP.split(text or ""):
        if piece:
            out.append({"text": piece, "flag": bool(_GAP.fullmatch(piece))})
    return out


def _bold_lead(p: Paragraph) -> int:
    """How many leading characters are bold ("Nexagen Response:", "Assumption 1:")."""
    n = 0
    for r in p.runs:
        if not r.bold or not r.text:
            break
        n += len(r.text)
    return n if n < len(p.text) else 0


def _paragraph_block(i: int, p: Paragraph) -> dict | None:
    text = p.text
    if not text.strip():
        return None
    style = p.style.name if p.style is not None else ""
    m = _HEADING.match(style)
    if m:
        level = 0 if m.group(1).lower() == "title" else int(m.group(2) or 1)
        return {"id": f"b{i}", "kind": "heading", "level": level, "text": text, "spans": _spans(text),
                "editable": False}
    kind = "bullet" if _BULLET.search(style) else "para"
    return {"id": f"b{i}", "kind": kind, "text": text, "spans": _spans(text), "bold_lead": _bold_lead(p),
            "editable": len(text.split()) >= _MIN_WORDS}


def blocks(content: bytes) -> list[dict]:
    """The body for the preview. Tables are shown, not edited: their cells hold facts copied from
    the company's records (contracts, people), which a person changes in the file."""
    d = docx.Document(io.BytesIO(content))
    out: list[dict] = []
    for i, item in enumerate(d.iter_inner_content()):
        if isinstance(item, Paragraph):
            b = _paragraph_block(i, item)
            if b:
                out.append(b)
        elif isinstance(item, Table):
            rows = []
            for row in item.rows:
                cells, last = [], None
                for cell in row.cells:
                    if last is not None and cell._tc is last:  # a merged cell repeats itself
                        continue
                    last = cell._tc
                    cells.append(_spans(cell.text))
                rows.append(cells)
            if any(any(c for c in r) for r in rows):
                out.append({"id": f"b{i}", "kind": "table", "rows": rows, "editable": False})
    return out


def plain_text(content: bytes, limit: int = 60000) -> str:
    """The document as text, in order, for the writer to start a rewrite from."""
    lines = []
    for b in blocks(content):
        if b["kind"] == "table":
            lines += [" | ".join("".join(s["text"] for s in c) for c in r) for r in b["rows"]]
        else:
            lines.append(("#" * b.get("level", 0) + " " if b["kind"] == "heading" else "") + b["text"])
    return "\n".join(lines)[:limit]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def locate(d, block_id: str, seen_text: str) -> Paragraph:
    """The paragraph the person picked: at its position if the text still matches, else the one
    paragraph anywhere in the body with exactly that text. Anything else is BlockChanged."""
    want = _norm(seen_text)
    body = list(d.iter_inner_content())
    m = re.fullmatch(r"b(\d+)", block_id or "")
    if m and int(m.group(1)) < len(body):
        p = body[int(m.group(1))]
        if isinstance(p, Paragraph) and _norm(p.text) == want:
            return p
    same = [p for p in body if isinstance(p, Paragraph) and _norm(p.text) == want]
    if len(same) == 1:
        return same[0]
    raise BlockChanged("That paragraph has changed in the file since you opened it. "
                       "Refresh the preview and pick it again.")


def replace_paragraph(content: bytes, block_id: str, seen_text: str, new_text: str) -> bytes:
    """`content` with one paragraph's words replaced. Its style (justified body, bullet, spacing)
    stays; review markers are highlighted and a "Nexagen Response:" lead stays bold, as the
    renderer prints them. Every other paragraph is untouched."""
    d = docx.Document(io.BytesIO(content))
    p = locate(d, block_id, seen_text)
    size = next((r.font.size for r in p.runs if r.font.size), None)
    for r in list(p.runs):
        r._r.getparent().remove(r._r)
    text = new_text.strip()
    lead = _RESPONSE.match(text)
    if lead:
        _runs(p, lead.group(1) + " ", bold=True)
        text = text[lead.end():]
    _runs(p, text, size=int(size.pt) if size else None)
    buf = io.BytesIO()
    d.save(buf)
    out = buf.getvalue()
    docx.Document(io.BytesIO(out))  # it must still open, or nothing is uploaded
    return out


def neighbours(content: bytes, block_id: str, seen_text: str, each: int = 2) -> tuple[str, str, str]:
    """(section heading, the paragraphs before, the paragraphs after) — context for the rewrite."""
    d = docx.Document(io.BytesIO(content))
    target = locate(d, block_id, seen_text)
    body = [x for x in d.iter_inner_content() if isinstance(x, Paragraph) and x.text.strip()]
    idx = next(i for i, x in enumerate(body) if x._p is target._p)
    heading = next((x.text for x in reversed(body[:idx]) if _HEADING.match(x.style.name or "")), "")
    plain = [x for x in body if not _HEADING.match(x.style.name or "")]
    j = next(i for i, x in enumerate(plain) if x._p is target._p)
    before = "\n".join(x.text for x in plain[max(0, j - each):j])
    after = "\n".join(x.text for x in plain[j + 1:j + 1 + each])
    return heading, before, after
