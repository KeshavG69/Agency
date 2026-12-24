"""Gather a solicitation's ORIGINAL files as text, for work that can't use the digest.

`opportunity.document_text` is built for the Analyst: a long package is summarised to fit a
context window, which keeps the gist and loses the specifics. Compliance work needs those
specifics (a page limit, a font, a form number), so this re-reads the source: the uploaded files
for a manual opportunity, the live SAM.gov attachments for a notice. The digest is only the last
resort, and the result says so (`from_summary`) so the UI can warn the reader.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.settings import settings
from client.crm_store import get_crm_store
from client.idrive_storage import get_idrive_storage
from utils.doc_parse import parse_document
from utils.sam_documents import (MAX_FILE_BYTES, NOTICE_HEADING, is_open_file, list_attachments,
                                 notice_description, select_attachments, zip_members)

logger = logging.getLogger(__name__)

# Language that marks submission instructions and scoring. Counted, not just matched: nearly every
# file in a package says "solicitation" somewhere, so a yes/no test put an acronym list ahead of
# the RFP itself.
_INSTRUCTION = re.compile(
    r"instructions?,? (conditions|to offerors|for (the )?(preparation|submission))|"
    r"(proposal|quot\w+) (preparation |submission )?instructions|submission instructions|"
    r"evaluation (factors|criteria)|section [lm]\b|\b[lm]\.\d+\b|52\.212-[12]|page limit|"
    r"\bvolume (i{1,3}|iv|[1-4])\b|offerors? (shall|must) submit|basis (for|of) award",
    re.I)
# Kept around each instruction hit when a file is too big to read whole. Federal RFPs put
# Sections L and M near the END, so simply keeping the opening pages loses exactly these.
_WINDOW = 5000


def _score(name: str, text: str, focus: re.Pattern = _INSTRUCTION) -> int:
    """How much `focus` language a file holds. The name counts: it's a deliberate signal."""
    return len(focus.findall(text)) + 50 * len(focus.findall(name.replace("_", " ")))


_GAP = "\n\n[…]\n\n"


def _focus(text: str, room: int, focus: re.Pattern = _INSTRUCTION) -> str:
    """Fit a long file into `room` characters, keeping the opening (cover, dates, amendments)
    and the passages around its instructions, in document order."""
    if len(text) <= room:
        return text
    spans = [(0, min(6000, room))]
    for m in focus.finditer(text):
        lo, hi = max(0, m.start() - _WINDOW // 5), m.start() + _WINDOW
        if lo <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], hi))
        else:
            spans.append((lo, hi))
    # Room left after the instruction passages goes to the document from its start: a file with
    # few such passages (a model agreement, a work statement) was otherwise cut to its first
    # 6,000 characters however much room it had.
    spare = room - sum(min(hi, len(text)) - lo for lo, hi in spans)
    if spare > 0:
        merged = [(0, spans[0][1] + spare)]
        for lo, hi in spans[1:]:
            if lo <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        spans = merged
    out, used = [], 0
    for lo, hi in spans:
        # The "[…]" between passages counts toward the room: a result even a little over it
        # pushed the last short files of a package out.
        piece = text[lo:hi][: room - used - (len(_GAP) if out else 0)]
        if not piece:
            break
        used += len(piece) + (len(_GAP) if out else 0)
        out.append(piece)
    return _GAP.join(out)


def _shares(sizes: list[int], cap: int) -> int:
    """The most any one file may take so that all of them fit in `cap`: short files are kept
    whole, and what they leave is split evenly between the long ones."""
    left = cap
    for n, size in enumerate(sorted(sizes)):
        share = left // (len(sizes) - n)
        if size > share:
            return share
        left -= size
    return cap


@dataclass
class SolicitationFiles:
    text: str = ""
    read: list[str] = field(default_factory=list)      # files whose text was read
    not_read: list[str] = field(default_factory=list)  # attachments left out, or unreadable
    from_summary: bool = False                         # only the stored digest was available
    truncated: bool = False                            # the package was over the size cap
    files: list = field(default_factory=list)          # (name, whole text) of each file read
    focus: re.Pattern = _INSTRUCTION

    def fitted(self, cap: int) -> str:
        """The same files cut to a smaller size, for a model that can't take the whole text."""
        if len(self.text) <= cap or not self.files:
            return self.text
        return _fit(self.files, cap, self.focus, [n for n in self.not_read if "(package too large)" not in n])[0]


def _manual_files(opp: dict) -> list[tuple[str, str]]:
    crm, storage = get_crm_store(), get_idrive_storage()
    out = []
    for d in crm.list_documents(opp["id"]):
        if d.get("agent_id") != "manual_upload":
            continue
        url = storage.get_presigned_url(d["object_key"], expiration=3600) if d.get("object_key") else d.get("url")
        if not url:
            continue
        name = d.get("title") or "document"
        out.append((name, parse_document(url, filename=name, timeout=120.0) or ""))
    return out


def _sam_files(notice_id: str, result: SolicitationFiles) -> list[tuple[str, str]]:
    page = notice_description(notice_id)
    out = [(NOTICE_HEADING, page)] if page else []
    raw = list_attachments(notice_id)
    if not raw:
        return out
    seen: set[str] = set()
    open_ids = {str(a.get("resourceId")) for a in raw if is_open_file(a)}
    for a in select_attachments(raw):
        # The Analyst's digest skips "boilerplate" (forms, templates, questionnaires, pricing
        # sheets): they say nothing about whether to bid. For WRITING the bid they are the
        # opposite: the compliance matrix template lists every volume and section, and the
        # personnel, résumé and past-performance templates are documents to hand in. PEREGRINE
        # Sentry was read as five items because half its public files were skipped this way.
        form = (a.reason or "").startswith("boilerplate") and a.ext in (".docx", ".doc", ".pdf", "docx", "pdf")
        if a.ext == ".zip" and a.resource_id in open_ids and (not a.size or a.size <= MAX_FILE_BYTES):
            inside = _zip_files(a)  # templates and forms usually arrive zipped
            # the same template often sits in two zips: the first listed (the newest) is kept
            out += [f for f in inside if f[0].rsplit(" / ", 1)[-1] not in seen]
            seen.update(f[0].rsplit(" / ", 1)[-1] for f in inside)
            if not inside:
                result.not_read.append(f"{a.name} (could not be read)")
            continue
        if not a.selected and not form:
            if not (a.reason or "").startswith(("deleted", "older version")):
                result.not_read.append(a.name)  # named for the model: a required blank form lives here
            continue  # a withdrawn file, or one an amendment replaced, is not part of the bid
        out.append((a.name, parse_document(a.download_url, timeout=120.0, filename=a.name) or ""))
    return out


_SHEET_CHARS = 20000


def _zip_files(a) -> list[tuple[str, str]]:
    """The documents inside one zip attachment, as ("zip name / file name", text)."""
    import tempfile

    try:
        r = httpx.get(a.download_url, follow_redirects=True, timeout=120)
        r.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        logger.warning("zip attachment %s: %s", a.name, exc)
        return []
    out = []
    for name, blob in zip_members(r.content):
        with tempfile.NamedTemporaryFile(suffix=Path(name).suffix.lower()) as tmp:
            tmp.write(blob)
            tmp.flush()
            text = parse_document(tmp.name, timeout=120.0, filename=name) or ""
        if Path(name).suffix.lower() in (".xlsx", ".xls", ".csv") and len(text) > _SHEET_CHARS:
            # a pricing workbook is 200,000 characters of empty cells: its start shows what it
            # is, and the writer opens the file itself to fill it
            text = text[:_SHEET_CHARS] + "\n[the rest of this workbook is not shown; open the file to use it]"
        out.append((f"{a.name} / {name}", text))
    return out


def gather_files(opp: dict, focus: re.Pattern = _INSTRUCTION) -> SolicitationFiles:
    """Read one opportunity's original files. `opp` needs `id`, and `notice_id` if from SAM.gov.

    `focus` is the language that matters to the caller: which files are read first, and which
    passages of an over-long file are kept. Defaults to submission instructions (Section L/M);
    the contract reader passes deliverable language (CDRLs, Section F)."""
    result = SolicitationFiles()
    if opp.get("source") == "manual" or not opp.get("notice_id"):
        files = _manual_files(opp)
    else:
        files = _sam_files(opp["notice_id"], result)

    readable = []
    for name, text in files:
        if text.strip():
            readable.append((name, text))
        else:
            result.not_read.append(f"{name} (could not be read)")

    if not readable:
        result.from_summary = True
        result.text = opp.get("document_text") or opp.get("description") or ""
        return result

    readable.sort(key=lambda f: _score(f[0], f[1], focus), reverse=True)
    result.files, result.focus = readable, focus
    result.text, result.read, left_out, result.truncated = _fit(readable, settings.SOLICITATION_READ_CHARS,
                                                                focus, result.not_read)
    result.not_read += left_out
    return result


def _fit(readable: list[tuple[str, str]], cap: int, focus: re.Pattern,
         not_read: list[str]) -> tuple[str, list[str], list[str], bool]:
    """The files as one text of at most `cap` characters (plus their headings):
    (text, names read, names left out for size, whether anything was trimmed).

    Over the cap, every file still gets in: short ones whole (a one-page form or template is a
    document to hand in), and the long ones share what is left, so one 100-page model agreement
    can't push the short forms out. PEREGRINE lost its personnel and résumé templates (1,227 and
    724 characters) to a rule that dropped any file once under 2,000 characters of room remained."""
    truncated = False
    if sum(len(t) for _, t in readable) > cap:
        share = _shares([len(t) for _, t in readable], cap)
        readable = [(n, _focus(t, share, focus) if len(t) > share else t) for n, t in readable]
        truncated = True
    used, parts, read, left_out = 0, [], [], []
    for name, text in readable:
        room = cap - used
        if room < min(2000, len(text)):  # only a file that does not fit, with next to no room left
            truncated = True
            left_out.append(f"{name} (package too large)")
            continue
        if len(text) > room:
            text, truncated = _focus(text, room, focus), True
        parts.append(f"===== FILE: {name} =====\n{text}")
        read.append(name)
        used += len(text)
    if not_read or left_out:
        parts.append("===== OTHER FILES IN THE PACKAGE (not read) =====\n" + "\n".join([*not_read, *left_out]))
    return "\n\n".join(parts), read, left_out, truncated
