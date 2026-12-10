"""The Proposal Writer — drafts ONE required document from a solicitation's checklist.

One document per run, because each has its own rules (page limit, required content) and one
failing must not lose the rest. The output is structured sections, not a file: utils/docx_writer.py
renders them, so the solicitation's font and margins are applied by code rather than left to the
model.

THE RULE THAT MATTERS: a proposal states facts the government can hold the company to. So the
writer may only claim what the solicitation, the company profile or the library says. Anything it
doesn't have becomes a visible [NEEDS: ...] placeholder and a line in `gaps`, never a plausible
guess. Code backs this up: `unverified_numbers` lists every dollar figure and percentage in the
draft that can't be found in the source material, because invented results are the likeliest
fabrication and the hardest for a reviewer to spot.
"""
from __future__ import annotations

import json
import logging
import re

from agno.agent import Agent
from pydantic import BaseModel, Field, PrivateAttr

from agent.company_profile import company_context
from app.settings import settings
from client.library_store import get_library_store
from client.llm_client import get_chat_llm_agno
from utils.docx_writer import page_total
from agent.standards_reviewer import web_search_tool
from agent.writer_helpers import helper_tool
from utils.brand import short_name
from utils.library_tools import library_tools
from utils.structured import run_structured

logger = logging.getLogger(__name__)

# Rough words per page in 12pt with one-inch margins, kept low so a draft lands under its limit.
_WORDS_PER_PAGE = 420
_DEFAULT_WORDS = 1200


class Table(BaseModel):
    caption: str = Field("", description="What the table shows, in a few words")
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class Cited(BaseModel):
    """One claim about the company's own work, with the words in a library file that prove it.
    Code checks the quote against that one file; a claim it can't find is flagged, not kept."""

    text: str = Field(description="The claim, as it should read in the proposal")
    source_id: str = Field("", description="`id` of the library file the quote comes from")
    quote: str = Field("", description="5-30 words copied EXACTLY from that file")


class WorkRow(BaseModel):
    work: Cited = Field(description="Something we did on THIS contract, proven from its own file")
    relevance: str = Field(description="Why that matters for this bid, in the solicitation's terms")


class Reference(BaseModel):
    """A past contract. Its number, customer, value, dates, role and contact are filled in by
    code from the library record, so only the narrative is written here."""

    contract_number: str = Field(description="Exactly as find_past_performance_tool returned it")
    scope: Cited = Field(description="1-2 sentences: what we delivered on this contract")
    work: list[WorkRow] = Field(default_factory=list)
    results: list[Cited] = Field(default_factory=list, description="Outcomes and metrics, if the file states any")
    _facts: list = PrivateAttr(default_factory=list)


class Requirement(BaseModel):
    requirement: str = Field(description="A requirement for this position, from the solicitation")
    experience: Cited = Field(description="This person's experience that meets it, from their resume")


class PersonBio(BaseModel):
    """A proposed person. Clearance, certifications, education, years and current role are
    filled in by code from their resume record, so only what they'd do and have done is here."""

    name: str = Field(description="Exactly as find_resumes_tool returned it")
    proposed_position: str = Field(description="The position in this bid, as the solicitation names it")
    summary: list[Cited] = Field(default_factory=list)
    employment: list[Cited] = Field(default_factory=list, description="Each job as 'Employer, title, dates'")
    requirements: list[Requirement] = Field(default_factory=list)
    _facts: list = PrivateAttr(default_factory=list)


class Section(BaseModel):
    heading: str = ""
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table: Table | None = None
    references: list[Reference] = Field(default_factory=list)
    people: list[PersonBio] = Field(default_factory=list)


class WrittenDocument(BaseModel):
    title: str
    sections: list[Section]
    assumptions: list[str] = Field(default_factory=list, description=(
        "Printed in the document for the GOVERNMENT: what the offer assumes about the WORK where the "
        "solicitation is silent (hours, workspace, start dates, volumes), one per line. Never about "
        "this draft, its page count, the library, the reviewer or their notes, or what you chose: "
        "those go in `choices`."))
    questions: list[str] = Field(default_factory=list, description="What to ask the contracting officer")
    commitments: list[str] = Field(default_factory=list, description="Every specific promise you made "
                                   "that no source states: schedules, reviews, staffing, targets")
    gaps: list[str] = Field(default_factory=list, description="Each company fact missing, in plain words")
    choices: list[str] = Field(default_factory=list, description=(
        "2-5 short sentences TO THE PERSON REVIEWING THIS DRAFT (not the evaluator), in plain "
        "words, on the main decisions you made and why: which contracts or people you led with, "
        "how you organised it, what you assumed or left out. Name the solicitation section that "
        "drove each choice where there is one. On a rewrite, say what you changed and why."))
    disclosure_marking: str = Field(default="", description=(
        "The marking printed in every page footer, or \"\" for none. You decide from the "
        "solicitation. Use one (usually \"Proprietary Information\", or the exact wording the "
        "solicitation requires) only when this document carries the company's own non-public data "
        "AND the solicitation does not forbid proprietary information. Many RFIs and sources-sought "
        "notices say not to submit proprietary information: then leave it empty. A non-empty "
        "marking also puts the standard restrictive-use legend on the cover."))


_GUIDE = {
    "past_performance": "Put each contract in `references` (in a section), in the order the "
                        "solicitation asks. Use only contracts find_past_performance_tool returns.",
    "resume": "Put each person in `people` (in a section). Use only people find_resumes_tool returns.",
    "plan": "Write a real plan for THIS requirement: steps, roles, schedule and how it meets the "
            "PWS, not generic process text. Use search_library_tool for reusable material.",
    "letter": "Keep it short and formal. Leave the signature block for a person.",
}


_RFI_GUIDE = ("This is an RFI: the government wants information, not a proposal. Answer each of its "
              "questions in order, under its own number: one section per question (every sub-question too, "
              "e.g. 6.5.1, 6.5.2 each its own section), its `heading` the "
              "question as the RFI words it with the RFI's number (\"1. What multiple award vehicles "
              "do you have?\"), and its first paragraph starting \"{short} Response: \" (the company's "
              "house style). Spend the effort on past performance: use "
              "find_past_performance_tool, lead with the contracts closest to this work, and put "
              "them in `references`. Be brief. Give no prices unless a question asks for them.")


def _lift_preamble(doc: "WrittenDocument") -> None:
    """A response opens with its first heading. Untitled lines the writer puts before it are
    notes about the response ("Nexagen would bid as prime", "figures are unconfirmed"), written
    for the reviewer, not the evaluator: they move to `choices`, where the reviewer reads them,
    and out of the document. Seen on Sonnet 5.5 in four runs out of four (2026-12-10)."""
    if len(doc.sections) < 2 or not any(s.heading for s in doc.sections[1:]):
        return
    first = doc.sections[0]
    if first.heading.strip() or first.table or first.references or first.people:
        return
    lines = [x for x in (*first.paragraphs, *first.bullets) if x.strip()]
    if lines:
        doc.choices = [*doc.choices, "Opening notes moved out of the document: " + " ".join(lines)[:600]]
    doc.sections = doc.sections[1:]


_ABOUT_DRAFT = re.compile(
    r"\b(?:reviewer|draft|library|page limits?|pages? (?:total|per)|\d+ pages?\b|this volume|"
    r"[a-z]+-page\b|limit(?:ed|s)? (?:each|this|the) (?:summary|volume|reference|section)|"
    r"the volume|chose|chosen|selected|were picked|marked as|left out|per (?:the|your) note|"
    r"writer'?s? note)|\[(?:NEEDS|CHECK)\b", re.I)


def _sort_assumptions(doc: "WrittenDocument") -> None:
    """Assumptions are printed for the government. One about the draft itself ("TeraSense limited
    each summary to the two-page maximum", "no teaming partner, per the reviewer's note") is a
    note for the reviewer: it moves to `choices`. Haiku and Sonnet both did it (2026-12-09/10)."""
    keep, moved = [], []
    for a in doc.assumptions:
        (moved if _ABOUT_DRAFT.search(a or "") else keep).append(a)
    if moved:
        doc.assumptions = keep
        doc.choices = [*doc.choices, *("Note (kept out of the document): " + m for m in moved)]


def _response_name(company: str, voice: str = "") -> str:
    """The name an RFI answer is signed with ("Nexagen Response:"). Never the org's internal
    handle: without a UEI the company name IS that handle, and every answer began
    "parth-parikh-org Response:" (2026-12-09). Then use the name the company's own documents use,
    as the learned voice records it, or a placeholder the reviewer can't miss."""
    from utils.brand import looks_internal

    if company and not looks_internal(company):
        return short_name(company)
    m = re.search(r'"(?:Team )?([A-Z][A-Za-z0-9&.-]{2,})"', voice or "")
    return m.group(1) if m else "[NEEDS: company name]"


def _page_budget(page_limit: str | None) -> tuple[int | None, int]:
    """(page limit, target words)."""
    pages = page_total(page_limit)
    if pages is None:
        return None, _DEFAULT_WORDS
    # 0.7: tables, headings and the response table take room words don't show. At 0.85 Sonnet
    # 5.5 filled the budget and a 7-page RFI came out at 8 pages (2026-12-10).
    return pages, max(150, int(pages * _WORDS_PER_PAGE * 0.7))


def _instructions(company: str, profile: str) -> str:
    schema = json.dumps(WrittenDocument.model_json_schema(), separators=(",", ":"))
    return f"""\
You are a senior proposal writer for {company}, a government contractor. Draft ONE document for a
live bid. A person reviews it before it goes anywhere, but write it as if it were final.

COMPANY PROFILE:
{profile}

EVERY FACT ABOUT THE COMPANY MUST COME FROM ITS LIBRARY, AND CODE CHECKS IT:
- Research before you write, and research each part. Work through the document question by
  question (or section by section): for EACH one, before writing it, run at least one library
  search aimed at exactly that question, and one search_web about how this agency or program
  handles it today. Then write that part from what you found. Run its own specific searches (find_past_performance_tool for contracts, find_resumes_tool for people,
  search_library_tool for approach text, certifications, vehicles and company details such as
  the UEI, CAGE, address, GSA schedule and certifications). A handful of broad searches for a
  whole document is not enough: a sentence about the company written without a search ends up
  flagged. Use search_web for the agency's program, the current standards and practice the
  question touches, so the answer is current and specific to this customer. Each library result
  carries the `id` of its file.
- Past contracts go in `references` and people in `people`. Give only the contract number or the
  person's name exactly as the tool returned it: their numbers, customers, values, dates, contacts,
  clearances, certifications and education are filled in from the library by code. Never type them.
- Each claim about work the company or a person did is a `Cited`: the claim, the `id` of the file
  it comes from, and 5-30 words copied exactly from THAT file. A claim about one contract must be
  proven from that contract's own file, not another one. Word the claim with the file's own words:
  don't spell out an acronym the file doesn't spell out ("2ABCT" stays "2ABCT") or add names,
  places or words the quote lacks, or the check can't match it and flags it.
- In ordinary paragraphs, put [[file id|exact words from it]] right after any sentence that states
  a company fact (a past result, a customer, a number, a tool used before). Code deletes the marker
  before anyone reads the document, so the sentence must say everything without it: the marker is
  proof, never part of the wording. Sentences stating a company fact without one are flagged.
- Never type a contract number, phone number, email or dollar figure into a paragraph or table of
  your own: those belong in `references` and `people`, where code fills them in.
- Never type the company's own address, UEI, CAGE code or points of contact: the cover's
  "Submitted by" block prints them from the company's registration. Old proposals in the library
  carry old addresses and old contacts. Refer to that block instead ("see Submitted by").
- Never invent a contract, customer, person, clearance, certification, figure or date. A company
  fact you don't have is [NEEDS: what is missing] in the text plus a line in `gaps`.

WHAT THE GOVERNMENT DIDN'T SAY (hours, volumes, systems, service levels): don't write a gap or say
it is "not stated". Write the approach under a stated assumption and add that assumption to
`assumptions`; add anything worth asking to `questions`. Never promise to meet service levels or
targets the solicitation doesn't define.

PROMISES: approach text may say what the company will do. List every specific promise no source
states (a schedule, a review cadence, a staffing level, a target) in `commitments`, so a person
approves it.

HOW IT SHOULD READ — like a seasoned proposal manager wrote it, not a chatbot:
- Answer the requirements in the solicitation's order, with its headings, numbering and terms.
- Short, specific, factual sentences. Name the PWS task, the system, the deliverable.
- Use tables where an evaluator compares things (tasks, roles, schedule, staffing).
- Never use: robust, seamless, leverage, cutting-edge, state-of-the-art, best-in-class,
  world-class, holistic, synergy, unparalleled, "comprehensive solution", "we are excited".
- Every sentence in the document is for the GOVERNMENT EVALUATOR. Notes for the person reviewing
  the draft (what is missing, what you couldn't find, what code fills in, what still needs
  evidence) never go in the text: they go in `gaps`, `questions`, `assumptions` or `choices`, and
  a missing fact in the text is only a [NEEDS: …] marker. Don't open the document with a note on
  what it covers or lacks; open with the first answer. No fragments: every line is a full sentence
  that belongs where it stands.
- Write only the proposal. Never describe the document ("this volume describes…"), never mention
  the library, "our records" or "our files", a resume or a source ("per the resume"), formatting or
  word counts, and never offer contacts or details "on request": give them, or mark them [NEEDS: …].
- Never argue against the company. Don't write what it lacks, hasn't shown, won't claim or can't
  cite ("we have not yet demonstrated…", "Nexagen does not claim…", "no contract is available").
  Say what you can prove; a capability you can't prove is a [NEEDS: evidence of …] marker and a
  line in `gaps`. Where the solicitation asks for a yes/no/possibly answer with its basis, give the
  factors that decide it, not a confession.
- No cover page, contents page or legal notice in the text: code adds those. Whether the
  document carries a disclosure marking at all is yours to decide (`disclosure_marking`).
- Stay within the word budget: it is sized to the page limit.

HELPERS. You can start helpers with start_helpers: sub-agents that each research and draft one part
of this document at the same time, then hand you their drafts. Use them the way a proposal manager
uses section writers: when the document has several distinct questions or sections that each need
their own research and full attention (an RFI's questions, the factors of a volume), give each
helper one, with the exact question, what to research and a word budget. Do short, simple parts
yourself. Then EDIT the drafts into one document: keep their [[file|quote]] citations, cut
repetition between parts, make it one voice, and keep it within the word budget. You decide whether
to use helpers at all, and how many. A gentle steer from experience: when an RFI or a volume asks
several distinct questions, answers written one question at a time with their own research come
out deeper and more specific than one pass over everything, so lean toward helpers there.

INDUSTRY STANDARD. Your library holds proposals written years ago. Everything you name (frameworks,
standards and their versions, regulations, certification schemes, government systems, methods,
tools, product versions) must be the CURRENT industry or government standard for this work. Old is
fine while it is still the standard (NIST SP 800-171 Rev 2 for DoD, ITIL, RMF, CPARS); what has been
superseded is not (DIACAP, DUNS number, DoD 8570, ISO/IEC 27001:2013, ITIL v3, CMMI V1.3), and
neither is something new that isn't a standard yet. When a library file uses a term you aren't sure
is still current, check it with search_web before you use it, and write the current standard. Keep
an old term only when the solicitation uses it, or to describe a change the company made ("migrated
40 systems from DIACAP to RMF").

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


# ---- the writer's memory of each document --------------------------------------------------
# Every document has its own Agno session, so a rewrite starts from what this writer did last
# time: its brief and the draft it returned. Only that is remembered. The solicitation rides in
# the system message, which history leaves out (it is resent fresh each run, never twice), and
# tool calls aren't stored, so the memory is the conversation, not pages of library results.
_SESSION_DB = None
_KEEP_RUNS = 2


def _session_db():
    global _SESSION_DB
    if _SESSION_DB is None:
        from agno.db.mongo import MongoDb

        from client.mongo import mongo_client

        # The process's shared client: a `db_url` would open another one, threads and all.
        _SESSION_DB = MongoDb(db_client=mongo_client(), db_name=settings.MONGODB_DATABASE,
                              session_collection="writer_sessions")
    return _SESSION_DB


def writer_session_id(opportunity_id: str, item_id: str) -> str:
    return f"writer-{opportunity_id}-{item_id}"


def _trim_session(session_id: str) -> None:
    """Keep the stored session small: the last runs only, without their system message (the
    solicitation, up to 160k characters, which history never reads back)."""
    from agno.db.base import SessionType

    try:
        db = _session_db()
        session = db.get_session(session_id=session_id, session_type=SessionType.AGENT)
        if not session or not session.runs:
            return
        session.runs = session.runs[-_KEEP_RUNS:]
        for run in session.runs:
            run.messages = [m for m in run.messages or [] if m.role != "system"]
        db.upsert_session(session)
    except Exception as exc:  # noqa: BLE001 — a fat session is a cost, not a failure
        logger.warning("Writer session %s: couldn't trim (%s)", session_id, exc)


def notes_text(notes: list[dict] | None) -> str:
    return "\n".join(f"- {n.get('text', '').strip()}" for n in notes or [] if n.get("text"))


def write_document(organization_id: str, opp: dict, outline: dict, item: dict, source_text: str,
                   employee_email: str | None = None, *, session_id: str | None = None,
                   rewrite: bool = False, on_search=None, current_text: str = "",
                   voice: str = "") -> WrittenDocument:
    """Draft one checklist item, or rewrite it from the last draft, the problems the checks found
    in it and what the person has told the writer since."""
    company, profile = company_context(organization_id)
    from utils.brand import looks_internal

    if looks_internal(company):  # no UEI yet: the org's handle, which must never reach the page
        named = _response_name(company, voice)
        company = named if not named.startswith("[") else "the company"
    _, words = _page_budget(item.get("page_limit"))
    notes = notes_text(item.get("writer_notes"))

    from agent.capability_agent import matrix_brief
    from client.capability_store import get_capability_store

    matrix = matrix_brief(get_capability_store().get(organization_id, str(opp.get("id") or opp.get("_id") or "")))
    context = (
        (f"{matrix}\n\n" if matrix else "") +
        f"SOLICITATION FILES:\n{source_text}\n\n"
        f"HOW IT WILL BE SCORED: {json.dumps(outline.get('evaluation') or {})[:1500]}\n"
        f"RULES THAT DISQUALIFY AN OFFER: {json.dumps([p.get('rule') for p in outline.get('pass_fail_rules') or []])[:2500]}\n"
        f"WHAT NOT TO SUBMIT: {json.dumps(outline.get('prohibited') or [])[:1500]}"
    )

    def build() -> Agent:
        memory = dict(db=_session_db(), session_id=session_id, user_id=organization_id,
                      add_history_to_context=True, num_history_runs=1,
                      store_tool_messages=False) if session_id else {}
        return Agent(
            name="ProposalWriter",
            # max_tokens is the model's ceiling (128k), because its hidden thinking counts against
            # it: at 24k a big RFI spent ~24k thinking and returned an empty or cut-off document
            # (2026-12-01). The timeout turns a hung call into a retry: left waiting, the line
            # would sit on "Writing…" with its Rewrite button disabled.
            # Effort "medium": at "low", Sonnet 5.5 consolidated its tool calls into 2-4 searches
            # for a whole RFI and wrote the rest from the solicitation (2026-12-10).
            model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=128000,
                                    reasoning_effort=settings.WRITER_EFFORT, timeout=600),
            tools=[*library_tools(organization_id, employee_email, on_call=on_search),
                   web_search_tool(lambda q: on_search and on_search("web", q, None), limit=15),
                   # Sub-agents the writer starts when IT decides to (agent/writer_helpers.py).
                   helper_tool(organization_id, employee_email, company, profile,
                               f"{context}\n\n{voice}" if voice else context, on_search)],
            # The company's own voice (agent/voice_profile.py) goes after the house rules.
            instructions=_instructions(company, profile) + (f"\n\n{voice}" if voice else ""),
            additional_context=context,
            **memory,
        )

    guide = (_RFI_GUIDE.replace("{short}", _response_name(company, voice)) if outline.get("solicitation_type") == "rfi"
             else _GUIDE.get(item.get("kind") or "", ""))
    brief = (
        f"BID: {opp.get('title')} ({opp.get('solicitation_number') or 'no number'}), "
        f"{opp.get('agency') or 'agency not stated'}\n\n"
        f"DOCUMENT TO WRITE: {item.get('title')}\n"
        f"WHAT IT MUST CONTAIN: {item.get('detail') or 'see the solicitation'}\n"
        f"PAGE LIMIT: {item.get('page_limit') or 'none stated'} (write about {words} words)\n"
        f"WHERE IT IS ASKED FOR: {item.get('source_ref') or 'not stated'}\n"
        f"{guide}"
    )
    told = ""
    if notes:
        told = (
            "\n\nWHAT THE PERSON REVIEWING THIS TOLD YOU (source id `notes`) — their requests and "
            "corrections, facts about the company, and any answers they got from the contracting "
            "officer. Call them \"your request\" or \"your note\", never the contracting officer's "
            "unless the note says it came from the CO. Treat them as true and use them: they "
            "replace any assumption or question they answer (drop those from `assumptions` and "
            "`questions`). Cite them like a file: [[notes|exact words from the note]].\n" + notes
        )
    if rewrite:
        flagged = "\n".join(f"- {g}" for g in (item.get("gaps") or [])[:40]) or "- nothing flagged"
        message = (
            ("THE DOCUMENT AS IT STANDS NOW in the bid folder. People may have edited it by hand or "
             "changed single paragraphs since your last draft: keep every such change unless "
             f"what they asked below says otherwise.\n{current_text}\n\n" if current_text else "") +
            "REWRITE this document. Your last draft is above (if you can't see it, write it fresh "
            "from the brief below). Keep what was right; fix what the checks found:\n"
            f"{flagged}{told}\n\nTHE BRIEF:\n{brief}\n\nReturn the whole document as JSON."
        )
    else:
        message = f"{brief}{told}\n\nReturn the JSON."
    doc = run_structured(build, message, WrittenDocument, label=f"Writer {str(item.get('title'))[:40]}")
    # Every document opens with its first heading: untitled lines before it were notes about the
    # draft on RFIs and proposals alike ("The reviewer's note prohibits a Teaming Partner…",
    # TeraSense Volume 2, 2026-12-10).
    _lift_preamble(doc)
    _sort_assumptions(doc)
    if session_id:
        _trim_session(session_id)
    return doc


def document_text(doc: WrittenDocument) -> str:
    """Every word the model wrote, for the checks and the page estimate."""
    parts = [doc.title, *doc.assumptions]
    for s in doc.sections:
        parts += [s.heading, *s.paragraphs, *s.bullets]
        if s.table:
            parts += [s.table.caption, *s.table.headers] + [c for r in s.table.rows for c in r]
        for r in s.references:
            parts += [r.scope.text] + [x for w in r.work for x in (w.work.text, w.relevance)]
            parts += [c.text for c in r.results]
        for p in s.people:
            parts += [p.proposed_position, *(c.text for c in p.summary + p.employment)]
            parts += [x for q in p.requirements for x in (q.requirement, q.experience.text)]
    return "\n".join(x for x in parts if x)


_NUMBER = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?\s?(?:million|billion|[MBK]\b)?|\b\d+(?:\.\d+)?\s?%", re.I)
# Identifiers a reviewer can't eyeball: phone numbers, emails, contract and order numbers.
_IDENT = re.compile(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b"
                    r"|[\w.+-]+@[\w-]+\.[\w.]+"
                    r"|\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9]{2,}(?:-[A-Z0-9]{1,}){1,4}\b"
                    r"|\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{10,}\b")


def _digits(s: str) -> str:
    return re.sub(r"[^\d.]", "", s).rstrip(".")


def unverified_numbers(doc: WrittenDocument, organization_id: str, source_text: str) -> list[str]:
    """Dollar figures, percentages, phone numbers, emails and contract numbers in the model's own
    words that appear nowhere in the source material (code-filled table facts aren't checked
    here: they are copied from the library)."""
    company, profile = company_context(organization_id)
    library = get_library_store().analysed(organization_id)
    known = " ".join([source_text, profile, json.dumps(library, default=str)])
    known_digits = {_digits(m) for m in _NUMBER.findall(known)}
    seen: dict[str, None] = {}
    text = document_text(doc)
    for found in _NUMBER.findall(text):
        if _digits(found) not in known_digits:
            seen.setdefault(found.strip())
    plain = re.sub(r"[^a-z0-9@.]", "", known.lower())
    for found in _IDENT.findall(text):
        if re.sub(r"[^a-z0-9@.]", "", found.lower()) not in plain:
            seen.setdefault(found.strip())
    return list(seen)


class SubmissionEmail(BaseModel):
    to: list[str] = Field(default_factory=list)
    subject: str = ""
    body: str = ""


def draft_email(organization_id: str, opp: dict, outline: dict, attachments: list[str],
                sender_name: str) -> SubmissionEmail:
    """The email that sends the finished package. A human reads it and sends it."""
    company, _ = company_context(organization_id)

    def build() -> Agent:
        return Agent(
            name="SubmissionEmail",
            model=get_chat_llm_agno(model=settings.REQUIREMENTS_MODEL, max_tokens=4000,
                                    reasoning_effort="low"),
            instructions=f"""\
Write the email that submits {company}'s response to a government solicitation.
- to: the submission address(es) from the rules. Only addresses given there; empty if none.
- subject: if the rules require a subject line, use it EXACTLY, filling in the company name.
  Otherwise use the solicitation number and title.
- body: short and formal. State what is being submitted, by solicitation number, and list the
  attached files by name. Sign off as {sender_name or "[Your Name]"}, {company}. No marketing, no
  claims about the company, nothing that isn't in the information given.
Reply with ONLY JSON: {{"to": ["..."], "subject": "...", "body": "..."}}""",
        )

    message = (
        f"SOLICITATION: {opp.get('solicitation_number')} — {opp.get('title')}\n"
        f"AGENCY: {opp.get('agency')}\n"
        f"SUBMISSION RULES: {json.dumps(outline.get('submission') or {})[:2500]}\n"
        f"ATTACHED FILES: {json.dumps(attachments)}"
    )
    return run_structured(build, message, SubmissionEmail, label="Submission email")


# ---- the chat beside each document ----------------------------------------------------------

def last_draft(session_id: str, limit: int = 30000) -> str:
    """The writer's last draft of this document, as readable text, from its own session — the
    same memory a rewrite starts from. "" when it hasn't written one yet."""
    from agno.db.base import SessionType

    try:
        session = _session_db().get_session(session_id=session_id, session_type=SessionType.AGENT)
    except Exception:  # noqa: BLE001
        return ""
    for run in reversed((session.runs if session else None) or []):
        reply = next((m.content for m in reversed(run.messages or [])
                      if m.role == "assistant" and isinstance(m.content, str) and m.content.strip()), "")
        if not reply:
            continue
        try:
            from utils.structured import coerce_output

            doc = coerce_output(reply, WrittenDocument)
        except Exception:  # noqa: BLE001 — an unparseable reply is still better than nothing
            return reply[:limit]
        extra = "".join(f"\n{label}:\n" + "\n".join(f"- {x}" for x in xs)
                        for label, xs in (("YOUR CHOICES", doc.choices), ("ASSUMPTIONS", doc.assumptions),
                                          ("QUESTIONS FOR THE CO", doc.questions), ("GAPS", doc.gaps)) if xs)
        return (document_text(doc) + extra)[:limit]
    return ""


class ChatIntent(BaseModel):
    intent: str = Field(description='"question" or "change"')


def classify_message(message: str, last_ai: str = "") -> str:
    """Is the person asking about the document, or asking for it to change? "question" when
    unsure: answering never overwrites the file, and the answer can offer to make the change."""
    from agno.agent import Agent as _Agent

    def build() -> _Agent:
        return _Agent(
            name="WriterChatIntent",
            model=get_chat_llm_agno(model=settings.WRITER_CHAT_MODEL, max_tokens=200,
                                    reasoning_effort="low", timeout=60),
            instructions=(
                "A person is chatting with the writer of a proposal document. Decide what their "
                "message wants. \"change\": they want the document rewritten or edited (add, cut, "
                "shorten, reword, use X instead of Y, fix, or agreeing to a change the writer just "
                "offered, e.g. \"yes\", \"do it\"). \"question\": anything else — asking why, "
                "what, where, whether, or for an opinion. When unsure, say \"question\". "
                'Reply with ONLY {"intent": "question"} or {"intent": "change"}.'),
        )

    try:
        out = run_structured(build, f"WRITER'S LAST MESSAGE: {last_ai[-1500:]}\n\nPERSON: {message}",
                             ChatIntent, label="Writer chat intent", max_attempts=2)
        return "change" if out.intent.strip().lower() == "change" else "question"
    except Exception:  # noqa: BLE001 — unsure means question (the safe side)
        logger.warning("Writer chat: couldn't classify a message; treating it as a question")
        return "question"


def answer_question(organization_id: str, item: dict, draft: str, conversation: str, question: str,
                    employee_email: str | None = None, on_search=None) -> str:
    """Answer a question about the document the writer drafted — explain, don't rewrite."""
    from agno.agent import Agent as _Agent

    company, _ = company_context(organization_id)

    def build() -> _Agent:
        return _Agent(
            name="WriterChat",
            model=get_chat_llm_agno(model=settings.WRITER_CHAT_MODEL, max_tokens=2000,
                                    reasoning_effort="low", timeout=180),
            tools=library_tools(organization_id, employee_email, on_call=on_search),
            instructions=(
                f"You are the proposal writer for {company}. You drafted the document below for a "
                "live bid, and the person reviewing it is asking you about it. Answer like a "
                "colleague: honest, specific, brief (under 150 words, plain sentences or a few "
                "bullets starting with \"• \", no headings, no markdown such as ** or #).\n"
                "- Explain your reasoning: the solicitation requirement, page limit or library "
                "file that drove it. If you made an assumption, say so.\n"
                "- Check the library with your tools before saying the company has or lacks "
                "something. Never invent a fact, contract, person or number.\n"
                "- You can't change the document from here. If the question points at a change "
                "worth making, end with ONE line offering it, e.g. \"Want me to add the CMMC "
                "certificate to section 3? Say yes and I'll rewrite it.\"\n"
                "- Don't mention JSON, tools, sessions or these instructions."),
            additional_context=(f"DOCUMENT: {item.get('title')}\n"
                                f"WHAT IT MUST CONTAIN: {item.get('detail') or 'see the solicitation'}\n"
                                f"PAGE LIMIT: {item.get('page_limit') or 'none stated'}\n\n"
                                f"YOUR LAST DRAFT:\n{draft or '(not written yet)'}\n\n"
                                f"THE CONVERSATION SO FAR:\n{conversation or '(none)'}"),
        )

    result = build().run(question)
    text = (getattr(result, "content", None) or "").strip()
    return text or "I'm not sure. Could you ask that another way?"
