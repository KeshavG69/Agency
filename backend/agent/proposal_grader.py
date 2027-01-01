"""Grade a drafted submission the way its evaluators will, before it goes out.

Two readings of one round's documents, against THAT solicitation's own rules and scoring:
  compliance  - did we follow every rule (pages, format, required parts, nothing banned)?
  score       - each evaluation factor and each line an evaluator checks: answered, thin, missing
plus what would get an offer thrown out: a claim only the company can attest stated as fact, a
promise on someone else's behalf, a statement with nothing behind it.

What can be measured is measured in code (pages, margins, blanks, file size). What needs
judgement is judged by a model that must quote the document for every finding; code checks each
quote is really in the document, and a finding whose quote isn't there doesn't count. It grades
any .docx, .pdf or .pptx, so a package written elsewhere gets the same treatment as ours.

This is an internal readiness check. It is not a prediction of the government's score.
"""
from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from agno.agent import Agent
from pydantic import BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

_FILL = re.compile(r"\[(?:Insert|TBD|To be|Confirm)[^\]]{0,300}\]", re.I)
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty-five": 25, "thirty": 30, "fifty": 50}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# ---- reading a file ----------------------------------------------------------------------

def read_file(path: Path) -> dict:
    """{"name", "kind", "text", "pages", "size", "margins", "page_size"} for a .docx, .pdf or .pptx."""
    import pdfplumber

    path = Path(path)
    ext = path.suffix.lower()
    out = {"name": path.name, "kind": ext.lstrip("."), "size": path.stat().st_size, "text": "", "pages": 0,
           "margins": None, "page_size": None}
    if ext == ".pptx":
        from pptx import Presentation

        parts = []
        for n, s in enumerate(Presentation(str(path)).slides, 1):
            body = "\n".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip())
            for sh in s.shapes:
                if getattr(sh, "has_table", False) and sh.has_table:
                    body += "\n" + "\n".join(" | ".join(c.text for c in r.cells) for r in sh.table.rows)
            notes = s.notes_slide.notes_text_frame.text if s.has_notes_slide else ""
            parts.append(f"--- slide {n} ---\n{body}" + (f"\n[speaker notes] {notes}" if notes.strip() else ""))
        out.update(text="\n\n".join(parts), pages=len(parts))
        return out
    pdf = path
    if ext == ".docx":
        from docx import Document

        d = Document(str(path))
        sec = d.sections[0]
        out["page_size"] = (round(sec.page_width.inches, 2), round(sec.page_height.inches, 2))
        out["margins"] = min(round(m.inches, 2) for s in d.sections
                             for m in (s.top_margin, s.bottom_margin, s.left_margin, s.right_margin))
        tmp = Path(tempfile.mkdtemp(prefix="grade_"))
        from agent.document_writer import _to_pdf  # the one gate, and a private profile per run

        _to_pdf(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp), str(path)],
                capture_output=True, timeout=180)
        pdf = tmp / path.with_suffix(".pdf").name
    pages: list[str] = []
    if pdf.exists():
        with pdfplumber.open(str(pdf)) as p:
            pages = [(pg.extract_text() or "") for pg in p.pages]
    # A Word file LibreOffice can't convert is still read (its text, as Word holds it); only its
    # page count is unknown, and 0 pages never fails a limit that a person must then check.
    out.update(text="\n\n".join(f"--- page {n} ---\n{t}" for n, t in enumerate(pages, 1)), pages=len(pages))
    if ext == ".pdf":  # what was typed into a form's fields is not in the pages' own text
        try:
            from utils import pdf_forms

            typed = pdf_forms.filled_text(path.read_bytes())
            if typed:
                out["text"] += "\n\n" + typed
        except Exception:  # noqa: BLE001
            pass
    if ext == ".docx":
        # A PDF's text runs ACROSS a table's columns line by line, so the words of one cell are
        # never together: an innovation table read that way can't be quoted, and every finding
        # from it failed the proof check. Read the body as Word holds it, a table cell by cell,
        # and keep the PDF's text beside it as a second place a quote may be proven.
        out["proof"] = out["text"]
        out["text"] = _docx_text(d) or out["text"]
    return out


def _docx_text(d) -> str:  # noqa: ANN001
    """A Word file's body in reading order: paragraphs, and each table row as 'cell | cell'."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    lines: list[str] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, d).text.strip()
            if text:
                lines.append(text)
        elif tag == "tbl":
            for row in Table(child, d).rows:
                cells, seen = [], set()
                for c in row.cells:  # a merged cell is returned once per column it spans
                    if id(c._tc) not in seen:
                        seen.add(id(c._tc))
                        cells.append(" ".join(c.text.split()))
                lines.append(" | ".join(cells))
    return "\n".join(lines)


# ---- what code can measure ---------------------------------------------------------------

# A limit that names parts which do not count, beyond a cover page.
_LEFT_OUT = re.compile(r"(exclud\w*|not includ\w*|exclusive of|do(?:es)? not count|not count\w* (?:toward|against)|"
                       r"outside the (?:page )?limit)(?![^.;]{0,25}\bcover (?:page|sheet)?\s*(?:[.;)]|$))", re.I)
# How much of one document the reviewer is given. A 50-page volume with its appendices is about
# 200,000 characters; at the old 90,000 the reviewer never saw the second half and marked what
# it held (personnel, management, resumes) as thin or missing.
_DOC_CHARS = 400_000


def page_allowance(limit: str | None) -> tuple[int | None, int]:
    """(pages allowed, extra pages that don't count) read from a stated limit such as 'Maximum of
    seven (7) pages plus cover page'. (None, 0) when no number is stated."""
    if not limit:
        return None, 0
    low = limit.lower()
    m = re.search(r"\((\d+)\)|(\d+)\s*(?:-|\s)?pages?|(\d+)\s+slides?", low)
    n = next((int(g) for g in (m.groups() if m else ()) if g), None)
    if n is None:
        n = next((v for w, v in _WORDS.items() if re.search(rf"\b{w}\b[^.]*\bpages?\b", low)), None)
    extra = 1 if re.search(r"(plus|excluding|not including|exclusive of)[^.;]*cover", low) else 0
    return n, extra


def measured_checks(doc: dict, item: dict, phase: dict) -> list[dict]:
    """Pass/fail checks code can make on one file. Each: {"check", "ok" (True/False/None), "detail"}."""
    checks: list[dict] = []
    rules = f"{phase.get('format_rules') or ''} {item.get('format') or ''} {item.get('page_limit') or ''}"
    n, extra = page_allowance(item.get("page_limit"))
    if n is not None:
        unit = "slides" if doc["kind"] == "pptx" else "pages"
        over = doc["pages"] > n + extra
        # A limit that leaves parts out of the count (resumes, contents, a cross-reference table)
        # can't be judged from the file's length: a 63-page volume with a 43-page body was
        # reported as breaking a 50-page limit and as a reason for rejection (2027-01-01).
        # Over the number with such a limit is for a person to count, not a failed rule.
        partly = over and bool(_LEFT_OUT.search(item.get("page_limit") or ""))
        checks.append({"check": f"Within the {unit} limit" if not partly else f"Count the {unit} that count toward the limit",
                       "ok": None if partly else not over,
                       "detail": f"{doc['pages']} {unit} in the file; limit {n}" + (" plus a cover" if extra else "")
                                 + f" (\"{(item.get('page_limit') or '')[:160]}\")"
                                 + (". The limit leaves some parts out of the count, so the file's length alone "
                                    "doesn't show whether it is met." if partly else "")})
    if doc.get("page_size") and re.search(r"8\.5\s*(x|by)\s*11", rules, re.I):
        checks.append({"check": "Page size 8.5 x 11", "ok": doc["page_size"] == (8.5, 11.0),
                       "detail": f"{doc['page_size'][0]} x {doc['page_size'][1]} inches"})
    m = re.search(r"(one|1|1\.0)[- ]inch margins?|margins?[^.;]{0,20}(one|1|1\.0)[- ]?(inch|\")", rules, re.I)
    if doc.get("margins") is not None and m:
        checks.append({"check": "One-inch margins", "ok": doc["margins"] >= 0.99,
                       "detail": f"smallest margin {doc['margins']} inches"})
    mb = re.search(r"(\d+)\s*MB", rules, re.I)
    if mb:
        size = doc["size"] / (1024 * 1024)
        checks.append({"check": f"File under {mb.group(1)} MB", "ok": size <= int(mb.group(1)),
                       "detail": f"{size:.1f} MB"})
    blanks = sorted(set(" ".join(b.split()) for b in _FILL.findall(doc["text"])))
    checks.append({"check": "No blanks left to fill", "ok": not blanks,
                   "detail": "none" if not blanks else f"{len(blanks)} to complete: " + "; ".join(b[:90] for b in blanks[:8])})
    return checks


# ---- what needs judgement ----------------------------------------------------------------

class Element(BaseModel):
    document: str
    name: str = Field(description="A required part of that document, as the solicitation names it")
    present: bool
    quote: str = Field("", description="5-25 words copied exactly from the document where it is")


class Point(BaseModel):
    id: str
    status: Literal["answered", "thin", "missing"]
    quote: str = Field("", description="5-25 words copied exactly from the documents that answer it; empty if missing")
    note: str = Field("", description="If thin or missing: what is lacking, in a few words")


class FactorRating(BaseModel):
    name: str
    rating: Literal["strong", "adequate", "weak"]
    why: str
    quote: str = ""


class Flag(BaseModel):
    kind: Literal["banned_content", "attested_as_fact", "promise_for_others", "unsupported_claim"]
    document: str
    quote: str
    why: str
    in_library: str = Field("", description="Leave empty. Code fills in the company file that holds this.")


class Judgement(BaseModel):
    elements: list[Element] = Field(default_factory=list)
    points: list[Point] = Field(default_factory=list)
    factors: list[FactorRating] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    fixes: list[str] = Field(default_factory=list, description="The 3-6 changes that would raise the rating most, most valuable first")


_INSTRUCTIONS = """You are a government source-selection evaluator, then a compliance reviewer, reading ONE
round's submission for an offeror. Be strict and literal: you credit only what is on the page.

You are given the round's rules, the evaluation factors, the lines an evaluator checks, and the
documents. Return:

elements - for each document, every part the solicitation REQUIRES in it (from its "what it must
  contain"): present or not, with the words that show it. A part is present when its section is
  there, even if it holds a blank for the company to complete (quote the section's heading or
  text); blanks are counted separately.
points - every line in "EACH LINE AN EVALUATOR CHECKS", by its id. "answered" = the documents say
  HOW, specifically. "thin" = mentioned or promised without the how. "missing" = not there.
  Be the evaluator, not the author. A line is "answered" only if the text would earn the credit
  as it stands today. It is "thin" when the how is generic (true of any contractor), when the
  passage that answers it is a blank still to be filled ("[Insert ...]", a name or record to
  come), or when it rests on a person, tool or experience the documents do not yet name.
factors - each evaluation factor: strong, adequate or weak, why, and the passage that best shows it.
flags - anything that could get the offer rejected or cost it trust:
  banned_content: CONTENT this round forbids that is actually in the documents (check NOT
    ALLOWED IN THIS ROUND). Page counts, delivery methods and anything the solicitation itself
    requires (a cover's company details, a required AI-use disclosure) are never banned content;
  attested_as_fact: a statement only the company can attest written as done or true (no conflict
    of interest exists, a review was completed, a form was sent, a certification is current),
    unless it is clearly a blank to complete. A disclosure the solicitation requires of which AI
    tool drafted the document is never one: it is true, and leaving it out is the violation;
  promise_for_others: a commitment on behalf of a third party (an incumbent, a partner, the government);
  unsupported_claim: a result, number or capability asserted as ALREADY true with nothing behind
    it. A target clearly offered as a target, an example labelled as an assumption, or a fact
    listed under FACTS THE COMPANY'S OWN FILES PROVE is not one.
  A proposal offering to work WITH the government (a joint board, a request, an assumption stated
  as one, "subject to Government approval") is not a promise for others; binding someone else to
  do something is ("the incumbent will keep", "Government civilians will attend").
fixes - what to change first. A price, signature or attestation the company must supply is one
  fix at most ("complete the blanks"), never several; length and format are fixes only where a
  measured check FAILED.

EVERY quote must be copied character for character from the documents (5-25 words, from one
place). Code checks them: a finding whose quote isn't in the documents is discarded. A blank such
as "[Insert ...]" is not a statement.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _judge(docs: list[dict], items: list[dict], phase: dict, bid: dict, measured: str = "",
           proven: str = "") -> Judgement:
    def build() -> Agent:
        return Agent(
            name="ProposalGrader",
            model=get_chat_llm_agno(model=settings.GRADER_MODEL, max_tokens=40000,
                                    reasoning_effort="medium", timeout=900),
            instructions=_INSTRUCTIONS.format(schema=json.dumps(Judgement.model_json_schema(), separators=(",", ":"))),
        )

    required = "\n".join(f"- {i.get('title')}: {i.get('detail') or ''}" for i in items)
    body = "\n\n".join(f"===== DOCUMENT: {d['name']} ({d['pages']} {'slides' if d['kind'] == 'pptx' else 'pages'}) "
                       f"=====\n{d['text'][:_DOC_CHARS]}" for d in docs)
    message = (
        f"ROUND: {phase.get('name')}\nFORMAT RULES: {phase.get('format_rules') or ''}\n"
        f"NOT ALLOWED IN THIS ROUND: {json.dumps(phase.get('prohibited') or [])}\n"
        f"ALLOWED IN THIS ROUND: {json.dumps(phase.get('allowed_here') or [])}\n\n"
        f"WHAT EACH DOCUMENT MUST CONTAIN:\n{required}\n\n"
        f"EVALUATION FACTORS: {json.dumps(bid.get('factors') or [], default=str)}\n"
        f"HOW SUBMISSIONS ARE RATED: {bid.get('rating_scale') or ''}\n\n"
        f"EACH LINE AN EVALUATOR CHECKS: {json.dumps(bid.get('scored_points') or [], default=str)}\n\n"
        + (f"ALREADY MEASURED BY CODE (final: do not re-count pages, slides, margins or file size, "
           f"and suggest no fix for a check that passed):\n{measured}\n\n" if measured else "")
        + (f"FACTS THE COMPANY'S OWN FILES PROVE (checked against the files; a statement of one of "
           f"these is supported, never an unsupported claim or an attestation):\n{proven[:12000]}\n\n" if proven else "")
        + f"{body}\n\nReturn the JSON."
    )
    return run_structured(build, message, Judgement, label=f"Grade {phase.get('name')}", max_attempts=2)


def _verify(j: Judgement, docs: list[dict]) -> int:
    """Discard findings whose quote isn't in the documents. Returns how many were discarded."""
    text = _norm(" ".join(f"{d['text']} {d.get('proof') or ''}" for d in docs))

    def has(q: str) -> bool:
        if not q or not _norm(q):
            return False
        if _norm(q) in text:
            return True
        # A quote taken across table cells or with a gap: every piece of it must be in the documents.
        parts = [_norm(x) for x in re.split(r"\s*(?:\||\.\.\.|…)\s*", q) if len(_norm(x)) >= 12]
        return len(parts) >= 2 and all(x in text for x in parts)
    # An answer that is still a blank earns nothing yet, whatever the model made of it.
    for p in j.points:
        if p.status == "answered" and _BLANK.search(p.quote or ""):
            p.status, p.note = "thin", (p.note + " The answer is still a blank for you to fill.").strip()
    dropped = 0
    for p in j.points:
        if p.status != "missing" and not has(p.quote):
            p.status, p.note = "thin", (p.note + " (the supporting passage could not be confirmed)").strip()
            dropped += 1
    for e in j.elements:
        if e.present and not has(e.quote):
            e.present, dropped = False, dropped + 1
    for name in ("flags",):
        kept = [x for x in getattr(j, name) if has(x.quote)]
        dropped += len(getattr(j, name)) - len(kept)
        setattr(j, name, kept)
    for f in j.factors:
        if f.quote and not has(f.quote):
            f.quote = ""
    return dropped


# ---- is a flagged claim in the company's own files? ---------------------------------------
# The reviewer is shown only the facts the master plan proved, a small part of the library, so a
# strict model calls any other true figure "unsupported" (GPT-6.1 Terra: 9 flags on a package
# where at least 7 were in the library). Code settles it: the figure and the words around it are
# looked up in the files themselves.

_COMMON = {"about", "above", "across", "after", "approximately", "based", "being", "below", "between", "company",
           "contract", "during", "every", "government", "including", "month", "monthly", "other", "program",
           "project", "provide", "provided", "services", "support", "supported", "supporting", "system", "systems",
           "their", "there", "these", "those", "through", "under", "using", "which", "while", "within", "years"}
_NEAR = 400  # characters either side of a figure in which the quote's own words must appear


def library_texts(organization_id: str, email: str | None = None) -> list[tuple[str, str]]:
    """(file name, text) of every library file the agents may use, ready for library_support."""
    from client.library_store import get_library_store

    store, out = get_library_store(), []
    rows = store.analysed(organization_id, email)
    try:  # every file in a few queries, not one query per file
        texts = store.source_texts(organization_id, [r.get("item_id") for r in rows])
    except Exception:  # noqa: BLE001 — fall back to one at a time below
        texts = None
    for row in rows:
        try:
            raw = texts.get(row.get("item_id")) if texts is not None else store.source_text(organization_id, row.get("item_id"))
            text = _norm(raw or "")
        except Exception:  # noqa: BLE001 — one unreadable file must not stop a review
            text = ""
        if text:
            out.append((row.get("name") or row.get("path") or "a library file", f" {text} "))
    return out


def library_support(quote: str, library: list[tuple[str, str]]) -> str:
    """The library file that holds this claim, or "". With a figure in it (a count, an amount, a
    contract or certificate number): one file must hold every figure, each with two of the
    claim's own words close by, so a bare "99.9%" in an unrelated file proves nothing. Without a
    figure: a run of eight of its words must be in one file as written."""
    figures = list(dict.fromkeys(_norm(f) for f in re.findall(r"(?<![A-Za-z0-9])\d[\d,.]*\d(?![A-Za-z0-9])", quote or "")))
    figures = [f for f in figures if len(f.replace(" ", "")) >= 2]
    words = list(dict.fromkeys(w for w in _norm(re.sub(r"(?<![A-Za-z0-9])\d[\d,.]*(?![A-Za-z0-9])", " ", quote or "")).split()
                               if len(w) >= 5 and w not in _COMMON))
    if not figures:
        run = _norm(quote).split()
        runs = [" " + " ".join(run[n:n + 8]) + " " for n in range(max(0, len(run) - 7))] if len(run) >= 8 else []
        return next((name for name, text in library if any(r in text for r in runs)), "")
    if not words:
        return ""  # a figure with none of the claim's own words to place it proves nothing
    need = min(2, len(words))

    def held(text: str, figure: str) -> bool:
        at = text.find(f" {figure} ")
        while at != -1:
            after = text[at + len(figure) + 2:at + len(figure) + 6]
            grouped = re.fullmatch(r"\d{3} ?", after) and re.fullmatch(r"\d{1,3}( \d{3})*", figure)
            near = text[max(0, at - _NEAR):at + len(figure) + _NEAR]
            if not grouped and sum(1 for w in words if f" {w} " in near) >= need:  # "8 500" is not "8 500 000"
                return True
            at = text.find(f" {figure} ", at + 1)
        return False

    return next((name for name, text in library if all(held(text, f) for f in figures)), "")


def _check_library(j: Judgement, library: list[tuple[str, str]]) -> list[dict]:
    """Settle the reviewer's flags against the library. An "unsupported" claim a company file
    holds is cleared (returned, so the scorecard can say so). A statement only the company can
    attest stays, since an old proposal can't show it is still true, but is marked as a thing to
    confirm rather than one that could disqualify."""
    cleared, kept = [], []
    for f in j.flags:
        name = library_support(f.quote, library) if f.kind in ("unsupported_claim", "attested_as_fact") else ""
        if name and f.kind == "unsupported_claim":
            cleared.append({"document": f.document, "quote": f.quote, "file": name})
            continue
        if name:
            f.in_library = name
            f.why = f"{f.why} An earlier company file ({name}) says this; confirm it is still current.".strip()
        kept.append(f)
    j.flags = kept
    return cleared


_AI_DISCLOSURE = re.compile(r"collecct|using the model|disclosure statement|(?:AI|SI) tool\(?s?\)? (?:used|utili[sz]ed)"
                            r"|tool(?:\(s\))? used:|generative (?:AI|SI) was used", re.I)


# ---- the scorecard -----------------------------------------------------------------------

_BLANK = re.compile(r"\[\s*(?:insert|needs|check|tbd|to be|fill)\b[^\]]*\]|_{6,}", re.I)


_PART_IDS = re.compile(r"\b(?:sf|dd|standard form|optional form|of)\s?\d+[a-z]?\b|\bsection [a-m]\b|"
                       r"\battachment [a-z0-9]+\b|\bexhibit [a-z0-9]+\b")
_PART_NOISE = {"signed", "completed", "complete", "form", "forms", "with", "from", "that", "this", "each",
               "blocks", "block", "copy", "copies", "required", "offeror", "offerors"}


def _same_file(a: str, b: str) -> bool:
    return _norm(Path(a or "").stem) == _norm(Path(b or "").stem)


def _own_file(part: str, title: str) -> bool:
    """Whether a required part named `part` is the document titled `title`: the same form or
    section number ("SF 33", "Section K"), or nearly all of its own words."""
    p, t = _norm(part), _norm(Path(title or "").stem)
    if not p or not t:
        return False
    ids = _PART_IDS.findall(p)
    if ids:
        return any(re.search(rf"\b{re.escape(i)}\b", t) for i in ids)
    words = [w for w in p.split() if len(w) > 3 and w not in _PART_NOISE]
    return len(words) >= 2 and sum(w in t.split() for w in words) / len(words) >= 0.75


def _document(said: str, names: list[str]) -> str:
    """The file a reviewer meant by a short name. It sometimes writes "Volume II" for
    "Volume II - Solicitation, Offer and Award.docx"; the screens and the fix notes find a
    document by its file name, and "Volume I" is also the start of II, III and IV, so a loose
    match opened the wrong file. Exact first, then the one file whose name begins with those
    words as whole words; otherwise left as it was."""
    want = _norm(Path(said or "").stem if re.search(r"\.(docx|pdf|pptx)$", said or "", re.I) else said)
    stems = {n: _norm(Path(n).stem) for n in names}
    for n, stem in stems.items():
        if stem == want:
            return n
    starts = [n for n, stem in stems.items() if want and stem.startswith(want + " ")]
    return starts[0] if len(starts) == 1 else said


def _name_documents(j: "Judgement", names: list[str]) -> None:
    for thing in [*j.elements, *j.flags]:
        thing.document = _document(thing.document, names)


def grade_phase(files: list[Path], items: list[dict], phase: dict, bid: dict, proven: str = "",
                library: list[tuple[str, str]] | None = None,
                beside: list[tuple[str, str]] | None = None) -> dict:
    """Grade one round's files. `items` are that round's checklist items (matched to files by
    order when names differ); `bid` is agent.phase_plan.BidPhases as a dict. `proven` are the
    company facts already checked against its library (agent.master_plan.proven_facts).
    `library` (library_texts) lets code clear a flagged claim the company's files do hold."""
    docs = [read_file(Path(f)) for f in files]
    by_doc = []
    for n, d in enumerate(docs):
        item = items[n] if n < len(items) else {}
        by_doc.append({"document": d["name"], "pages": d["pages"], "kind": d["kind"],
                       "checks": measured_checks(d, item, phase)})
    measured_text = "\n".join(f"- {d['document']}: {c['check']}: {'PASS' if c['ok'] else 'FAIL'} ({c['detail']})"
                              for d in by_doc for c in d["checks"] if c["ok"] is not None
                              and c["check"] != "No blanks left to fill")
    j = _judge(docs, items, phase, bid, measured_text, proven)
    _name_documents(j, [d["name"] for d in docs])
    # A flag on a fill-in blank is not a finding: a blank claims nothing. The reviewer sometimes
    # lists one anyway and says so in its own reason ("No flag: this is an explicit blank"). Done
    # here, for every grading, not only when the company's library is at hand to check claims.
    j.flags = [f for f in j.flags
               if not re.match(r"\s*no flag\b", f.why or "", re.I)
               and not _BLANK.fullmatch((f.quote or "").strip())]
    discarded = _verify(j, docs)
    if bid.get("ai_rules"):
        # The solicitation asks for an AI-use disclosure, and the writer's is a true statement of
        # the tool used. A light reviewer still called it an attestation (8 false "could
        # disqualify" on CNECTS), so those are removed here, whatever the model says.
        j.flags = [f for f in j.flags if not (f.kind == "attested_as_fact" and _AI_DISCLOSURE.search(f.quote))]
    in_library = _check_library(j, library) if library else []

    wanted = {str(p.get("id")) for p in bid.get("scored_points") or []}
    seen = {p.id: p for p in j.points if p.id in wanted} if wanted else {p.id: p for p in j.points}
    total = len(wanted) or len(seen)
    answered = sum(1 for p in seen.values() if p.status == "answered")
    thin = sum(1 for p in seen.values() if p.status == "thin")
    missing = total - answered - thin

    measured = [c for d in by_doc for c in d["checks"] if c["ok"] is not None]
    blanks = [c for d in by_doc for c in d["checks"] if c["check"] == "No blanks left to fill" and not c["ok"]]
    rule_checks = [c for c in measured if c["check"] != "No blanks left to fill"]
    # A part that is handed in as its own file is not missing from the volume that lists it: a
    # volume "containing" the SF 33 and Section K was marked short of both while each sat beside
    # it as its own document (2027-01-01).
    handed_in = [(d["name"], (items[n].get("title") if n < len(items) else "") or "") for n, d in enumerate(docs)]
    # `beside`: (file name, title) of this round's files that are not graded here (forms a person
    # signs). They are handed in all the same.
    handed_in += list(beside or [])
    for e in j.elements:
        if e.present:
            continue
        home = next((name for name, title in handed_in
                     if not _same_file(name, e.document) and (_own_file(e.name, title) or _own_file(e.name, name))), None)
        if home:
            e.present, e.quote = True, e.quote or f"(handed in as its own file: {home})"
    elements_missing = [e for e in j.elements if not e.present]
    to_confirm = [f for f in j.flags if f.kind == "attested_as_fact" and f.in_library]
    blockers = [f for f in j.flags if f.kind in ("banned_content", "attested_as_fact", "promise_for_others")
                and f not in to_confirm]
    rules_total = len(rule_checks) + len(j.elements) + 1
    rules_passed = sum(1 for c in rule_checks if c["ok"]) + sum(1 for e in j.elements if e.present) + (0 if blockers else 1)
    summary = {
        "compliance": {"passed": rules_passed, "of": rules_total,
                       "percent": round(100 * rules_passed / rules_total) if rules_total else None,
                       "failed_rules": [f"{c['check']}: {c['detail']}" for c in rule_checks if not c["ok"]],
                       "missing_parts": [f"{e.document}: {e.name}" for e in elements_missing]},
        "score": {"lines_checked": total, "answered": answered, "thin": thin, "missing": missing,
                  "percent": round(100 * (answered + 0.5 * thin) / total) if total else None,
                  "factors": [f.model_dump() for f in j.factors]},
        "could_disqualify": len(blockers),
        "unsupported_claims": sum(1 for f in j.flags if f.kind == "unsupported_claim"),
        "to_confirm": len(to_confirm), "cleared_by_library": len(in_library),
        "blanks_to_complete": sum(len(_FILL.findall(d["text"])) for d in docs) if blanks else 0,
    }
    if blockers or summary["compliance"]["failed_rules"]:
        summary["readiness"] = "Not ready: fix what could disqualify it"
    elif blanks or elements_missing or to_confirm:
        summary["readiness"] = "Needs the company's input before it can go"
    elif summary["score"]["percent"] is not None and summary["score"]["percent"] < 75:
        summary["readiness"] = "Compliant, but thin against the scoring"
    else:
        summary["readiness"] = "Ready for a final human review"
    return {"phase": phase.get("name"), "summary": summary, "documents": by_doc,
            "judgement": j.model_dump(), "quotes_discarded": discarded, "in_library": in_library,
            "note": "Internal readiness check against the solicitation's own rules and scoring. "
                    "It is not a prediction of the government's score."}


# ---- do the documents agree with each other? ----------------------------------------------

class Clash(BaseModel):
    what: str = Field(description="What differs, in one line: a name, date, number, term or commitment")
    first: str = Field(description="Document name")
    first_quote: str
    second: str = Field(description="The other document's name, or 'master plan'")
    second_quote: str


class Clashes(BaseModel):
    clashes: list[Clash] = Field(default_factory=list)


def check_consistency(files: list[Path], plan: str = "") -> list[dict]:
    """Where two documents of one bid (or a document and the plan) say different things."""
    docs = [read_file(Path(f)) for f in files]
    if len(docs) < 2 and not plan:
        return []

    def build() -> Agent:
        return Agent(
            name="PackageConsistency",
            model=get_chat_llm_agno(model=settings.GRADER_MODEL, max_tokens=12000, reasoning_effort="low", timeout=600),
            instructions=(
                "You are checking the documents of ONE bid against each other before they go to the "
                "government. Find every place two of them, or a document and the master plan, state "
                "DIFFERENT things about the same fact: a person's name for a role, a date or month, a "
                "target or number, a count, how a named method or acronym is spelled out, a commitment, "
                "the company's details. A fact given in one and simply absent in another is not a clash. "
                "A blank to fill is not a clash. Quote both sides exactly (5-25 words each). "
                "Reply with ONLY JSON matching: " + json.dumps(Clashes.model_json_schema(), separators=(",", ":"))),
        )

    each = max(8000, 160000 // max(1, len(docs)))
    body = "\n\n".join(f"===== {d['name']} =====\n{d['text'][:each]}" for d in docs)
    message = (f"MASTER PLAN:\n{plan[:30000]}\n\n" if plan else "") + body + "\n\nReturn the JSON."
    found = run_structured(build, message, Clashes, label="Package consistency", max_attempts=2)
    texts = {d["name"]: _norm(f"{d['text']} {d.get('proof') or ''}") for d in docs}
    plan_n = _norm(plan)

    def has(name: str, quote: str) -> bool:
        where = plan_n if name.strip().lower() == "master plan" else texts.get(name, "")
        return bool(quote) and _norm(quote) in where

    return [c.model_dump() for c in found.clashes if has(c.first, c.first_quote) and has(c.second, c.second_quote)]
