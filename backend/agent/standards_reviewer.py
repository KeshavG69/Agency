"""The Standards reviewer — the last read of a drafted proposal document, for industry standard.

WHY (Rajesh, 2026-12-01). The library is ten years of past proposals. A 2019 paragraph pasted into
a 2026 bid says "DIACAP" or "DoD 8570-certified staff", and an evaluator reads the whole offer as
stale; a writer who isn't technical can't tell. The test is not age, it is INDUSTRY STANDARD
(the user's rule, 2026-12-01):

    old and still the standard   -> keep        (NIST SP 800-171 Rev 2 for DoD; ITIL; CPARS)
    superseded                   -> replace     (DIACAP -> RMF, DUNS -> UEI, DoD 8570 -> 8140)
    not (yet) a standard         -> remove      (a new framework few use, a niche tool, a buzzword)

A fixed list can't keep up with that ("thousands and millions of things"), so an agent with web
search judges every framework, standard, method, tool, product version, program and policy named
in the document, the facts code copied in from the library included.

WHAT CODE STILL DECIDES (the agent proposes, code disposes):
  * a finding's `quote` must be found, exactly, in the block it names — or it's dropped;
  * a term the solicitation itself uses is left alone (echoing the RFP is compliant);
  * a change goes into the text only when it has a source link, and only in the writer's own
    words; facts about the company or a person (a resume's certification, a contract's details)
    are never rewritten — that would be inventing a fact — they become a line for the reviewer;
  * nothing here can cost the document: any failure is a line saying the check didn't run.
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date
from typing import Callable, Iterator, Literal

from agno.agent import Agent
from pydantic import field_validator, BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

# The most one review may take before the draft goes ahead without it.
REVIEW_SECONDS = 240

# Web searches one review may make: enough to check the doubtful terms, bounded in time and cost.
MAX_SEARCHES = 6


# ---- what the agent returns ---------------------------------------------------------------------

class Finding(BaseModel):
    block: int = Field(description="The [number] of the block the words are in")

    @field_validator("block", mode="before")
    @classmethod
    def _block_number(cls, v):
        """"[12]" or "12, 13": the first number. A review lost to this on 2026-12-10."""
        m = re.search(r"\d+", str(v))
        return int(m.group(0)) if m else -1
    quote: str = Field(description="The exact words in that block that are not industry standard: "
                                   "copied character for character, as short as makes sense")
    verdict: Literal["superseded", "not_standard"] = Field(
        description="superseded = replaced by a newer standard; not_standard = never became, or "
                    "is not yet, an industry or government standard for this kind of work")
    current: str = Field(description="What the current industry/government standard is, in plain words")
    replacement: str = Field(
        "", description="The exact words to put in place of `quote` so the sentence reads correctly "
                        "with the current standard. Empty to remove the words. Never invent a "
                        "company fact (a number, a certification, a date) in it.")
    why: str = Field(description="One sentence: what changed and when, or why it isn't a standard")
    source_url: str = Field("", description="The web page that shows it (from your search). Empty "
                                            "if you didn't search for it.")
    certain: bool = Field(False, description="True only for a change you are sure of without searching: "
                                             "widely known, years old (DIACAP -> RMF, DUNS -> UEI)")
    about_company: bool = Field(
        False, description="True when the words state something the COMPANY or a person holds, did or "
                           "is: a certification, appraisal, registration, contract vehicle, clearance. "
                           "Upgrading those would claim something they may not have.")


class StandardsReview(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    checked: int = Field(0, description="How many frameworks/standards/tools/methods you checked")

    @field_validator("checked", mode="before")
    @classmethod
    def _count(cls, v):
        m = re.search(r"\d+", str(v))
        return int(m.group(0)) if m else 0


# ---- every printed string, with a way to change it ----------------------------------------------

Block = tuple[str, str, Callable[[str], None]]  # (kind, text, put); kind: "prose" | "fact"


def printed_blocks(doc) -> Iterator[Block]:
    """Every string of a drafted document that ends up in the file. "prose" = the writer's words;
    "fact" = copied by code from a library record (a contract's details, a person's credentials).
    Reviewer-only fields (choices, gaps, questions, commitments) and proof quotes are left out."""

    def at(seq: list, i: int):
        return lambda v: seq.__setitem__(i, v)

    def attr(obj, name: str):
        return lambda v: setattr(obj, name, v)

    def facts(obj) -> Iterator[Block]:
        rows = getattr(obj, "_facts", None) or []
        for i, row in enumerate(rows):
            if isinstance(row, tuple) and len(row) == 2 and isinstance(row[1], str):
                yield "fact", f"{row[0]}: {row[1]}", (lambda v, i=i, k=row[0]: rows.__setitem__(i, (k, v)))

    yield "prose", doc.title, attr(doc, "title")
    for s in doc.sections:
        yield "prose", s.heading, attr(s, "heading")
        for i, t in enumerate(s.paragraphs):
            yield "prose", t, at(s.paragraphs, i)
        for i, t in enumerate(s.bullets):
            yield "prose", t, at(s.bullets, i)
        if s.table:
            yield "prose", s.table.caption or "", attr(s.table, "caption")
            for i, t in enumerate(s.table.headers):
                yield "prose", t, at(s.table.headers, i)
            for row in s.table.rows:
                for i, t in enumerate(row):
                    yield "prose", t, at(row, i)
        for r in s.references:
            yield "prose", r.scope.text, attr(r.scope, "text")
            for w in r.work:
                yield "prose", w.work.text, attr(w.work, "text")
                yield "prose", w.relevance, attr(w, "relevance")
            for c in r.results:
                yield "prose", c.text, attr(c, "text")
            yield from facts(r)
        for p in s.people:
            yield "prose", p.proposed_position, attr(p, "proposed_position")
            for c in p.summary:
                yield "prose", c.text, attr(c, "text")
            for c in p.employment:  # employer, title, dates: a fact about the person
                yield "fact", c.text, attr(c, "text")
            for q in p.requirements:
                yield "prose", q.requirement, attr(q, "requirement")
                yield "prose", q.experience.text, attr(q.experience, "text")
            yield from facts(p)
    for i, t in enumerate(doc.assumptions):
        yield "prose", t, at(doc.assumptions, i)


# ---- the agent ----------------------------------------------------------------------------------

def _instructions() -> str:
    schema = json.dumps(StandardsReview.model_json_schema(), separators=(",", ":"))
    return f"""\
You review ONE section of a US government proposal, just before it is submitted, for one thing:
does everything it names reflect the CURRENT INDUSTRY STANDARD? Today is {date.today():%d %B %Y}.

The text was assembled from the company's past proposals, some years old. Check every framework,
standard (and its version or year), regulation or policy, certification scheme, government system
or program, method, tool and product version it names. For each, decide:

  STANDARD     still the accepted industry/government standard for this work -> leave it. Being
               old is NOT a problem (NIST SP 800-171 Rev 2 is what DoD requires under its class
               deviation; ITIL, RMF, CPARS, Agile, Scrum are standard).
  SUPERSEDED   replaced by something newer that is now the standard -> report it, with what replaced
               it. (DIACAP -> RMF; DUNS number -> UEI; DoD 8570 -> DoDM 8140.03; ISO/IEC 27001:2013
               -> 27001:2022; ITIL v3 -> ITIL 4; CMMI V1.3 -> V3.0.)
  NOT STANDARD new, niche, vendor-specific or a buzzword that is not (yet) an accepted industry or
               government standard for this work -> report it, with the standard alternative, or
               with an empty replacement to remove it.

RULES
- REPORT EVERY ONE YOU FIND. Well-known retirements you are sure of (DIACAP, DUNS, DoD 8570,
  FedBizOpps, ITIL v3 …) need no search: set certain=true. Use search_web (at most {MAX_SEARCHES}
  searches) only for what you are NOT sure of, and for anything that may have changed recently —
  versions and revisions move (EIA-748 is at revision E since 2026, not D). Put the page in
  source_url. Not sure and couldn't confirm? Leave it out.
- about_company=true when the words state what the company or a person HOLDS or IS (certified to,
  appraised at, registered with, holds a … contract, is cleared). Your replacement is then what they
  should check or claim instead, never an upgraded claim ("certified to 27001:2013" must not become
  "certified to 27001:2022": they may not hold it).
- LEAVE ALONE: anything the SOLICITATION itself names or requires (it is quoted below); a sentence
  that describes a past change ("migrated 40 systems from DIACAP to RMF" is an achievement); the
  company's or a person's identity and history (names, contract numbers, dates, employers).
- Blocks marked (fact) are records copied from the company's files — a person's certification, a
  contract's details. Report a non-standard one, but its replacement is what a person must check
  ("confirm the certificate was renewed to 27001:2022"), because you can't change a fact.
- `quote` is copied EXACTLY from the block, character for character. `replacement` fits back into
  the sentence in its place. Never add a company fact (a number, a certification, a date) the block
  didn't already state.
- Be precise, not exhaustive: a clean document has zero findings. Do not report style, wording or
  anything that is merely less common.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def web_search_tool(on_search: Callable[[str], None] | None = None, limit: int = MAX_SEARCHES):
    """`search_web(query)` for an agent: Exa, a handful of results with their text, at most `limit`
    calls per agent, each one reported through `on_search` (the writer's chat shows it)."""
    from utils.agno_tools import create_exa_web_search_tool

    exa = create_exa_web_search_tool(num_results=5, text_length_limit=1500, find_similar=False,
                                     livecrawl="never")
    count = {"n": 0}

    def search_web(query: str) -> str:
        """Search the web for what is current: whether a framework, standard, version, tool or
        program is still the industry standard, and what replaced it. Returns pages with their text."""
        if count["n"] >= limit:
            return "Search limit reached. Decide from what you already found."
        count["n"] += 1
        if on_search:
            try:
                on_search(query)
            except Exception:  # noqa: BLE001
                pass
        t = time.monotonic()
        try:
            out = exa.search_exa(query, num_results=5)
            logger.info("Web search %.1fs: %s", time.monotonic() - t, query[:80])
            return out
        except Exception:  # noqa: BLE001
            logger.warning("Web search failed for %r", query[:80])
            return "The search failed. Decide from what you know, and don't report what you can't confirm."

    return search_web


def build_standards_reviewer(on_search: Callable[[str], None] | None = None) -> Agent:
    return Agent(
        name="StandardsReviewer",
        # The same ceiling as the writer: thinking counts against max_tokens, and a review that
        # thinks itself out of room returns nothing (2026-12-01).
        model=get_chat_llm_agno(model=settings.STANDARDS_MODEL, max_tokens=32000,
                                reasoning_effort="low", timeout=240),
        tools=[web_search_tool(on_search)],
        instructions=_instructions(),
    )


# ---- applying what it found ---------------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'").replace("“", '"').replace("”", '"')).strip()


def _tidy(s: str) -> str:
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"\s+([,.;:)])", r"\1", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r",\s*,", ",", s)
    return s.strip()


def apply_review(blocks: list[Block], review: StandardsReview, solicitation: str = "") -> tuple[list[str], dict]:
    """Put the agent's findings into the document under code's rules. Returns (lines for the
    reviewer, counts). Pure: no model, no I/O — what the unit tests exercise."""
    sol = _norm(solicitation).lower()
    lines: list[str] = []
    counts = {"replaced": 0, "removed": 0, "flagged": 0, "dropped": 0}
    seen: set[tuple[int, str]] = set()
    for f in review.findings:
        quote = _norm(f.quote)
        if not quote or not (0 <= f.block < len(blocks)) or (f.block, quote.lower()) in seen:
            counts["dropped"] += 1
            continue
        seen.add((f.block, quote.lower()))
        kind, text, put = blocks[f.block]
        live = _norm(text)
        if quote not in live:  # the proof gate: it must be there, exactly
            counts["dropped"] += 1
            continue
        if quote.lower() in sol:  # the solicitation names it: echoing the RFP is compliant
            counts["dropped"] += 1
            continue
        what = "superseded" if f.verdict == "superseded" else "not an industry standard"
        src = f.source_url.strip() if f.source_url.strip().startswith("http") else ""
        cite = f" Source: {src}" if src else ("" if f.certain else " (no source found: check it)")
        short = live if len(live) <= 160 else live[:157] + "…"
        if kind == "fact" or f.about_company or not (src or f.certain):
            counts["flagged"] += 1
            lines.append(f'Check "{f.quote.strip()}" ({what}; current: {f.current.strip()}). '
                         f'{f.why.strip()}{cite} In: "{short}"')
            continue
        new = _tidy(live.replace(quote, _norm(f.replacement), 1))
        if not re.search(r"\w", new):  # the whole block was the term: leave it to a person
            counts["flagged"] += 1
            lines.append(f'Check "{f.quote.strip()}" ({what}; current: {f.current.strip()}). '
                         f'{f.why.strip()}{cite}')
            continue
        put(new)
        blocks[f.block] = (kind, new, put)
        if f.replacement.strip():
            counts["replaced"] += 1
            lines.append(f'Updated to the current standard: "{f.quote.strip()}" -> '
                         f'"{f.replacement.strip()}". {f.why.strip()}{cite}')
        else:
            counts["removed"] += 1
            lines.append(f'Removed "{f.quote.strip()}" ({what}). {f.why.strip()}{cite}')
    return lines, counts


def review_standards(doc, solicitation: str, title: str = "",
                     on_search: Callable[[str], None] | None = None) -> tuple[list[str], dict]:
    """Review `doc` for industry standard and apply what holds up, in place. Never raises."""
    try:
        blocks = [b for b in printed_blocks(doc) if b[1] and re.search(r"[A-Za-z]", b[1])]
        if not blocks:
            return [], {}
        listing = "\n".join(f"[{i}] ({kind}) {_norm(text)}" for i, (kind, text, _) in enumerate(blocks))
        message = (f"DOCUMENT: {title}\n\nTHE SOLICITATION (what it names stays):\n"
                   f"{(solicitation or '')[:30000]}\n\nTHE DOCUMENT, BLOCK BY BLOCK:\n{listing}\n\n"
                   "Return the JSON.")
        # A hard wall-clock limit: one real draft took 55 minutes (2026-12-01). The agent runs in
        # its own thread; if it isn't back in time the draft goes ahead without it. A late
        # answer is simply dropped: only this thread ever changes the document.
        pool = ThreadPoolExecutor(max_workers=1)
        job = pool.submit(run_structured, lambda: build_standards_reviewer(on_search), message,
                          StandardsReview, label=f"Standards {title[:40]}", max_attempts=1)
        pool.shutdown(wait=False)
        try:
            review = job.result(timeout=REVIEW_SECONDS)
        except FutureTimeout:
            logger.warning("Standards review of %s took over %ss: skipped", title[:50], REVIEW_SECONDS)
            return ["The industry-standard check didn't finish in time on this draft, so read it for "
                    "outdated or non-standard frameworks, tools and terms before it goes out."], {"failed": 1}
        lines, counts = apply_review(blocks, review, solicitation)
        counts["checked"] = review.checked
        logger.info("Standards review %s: %s", title[:50], counts)
        return lines, counts
    except Exception:  # noqa: BLE001
        logger.exception("Standards review failed for %s", title[:50])
        return ["The industry-standard check didn't run on this draft, so read it for outdated or "
                "non-standard frameworks, tools and terms before it goes out."], {"failed": 1}
