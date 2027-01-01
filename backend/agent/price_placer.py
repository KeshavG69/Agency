"""Put the bid's price where the government asked for it.

PriceIQ works out the price and hands back its own workbook. A solicitation often supplies the
file the price must be submitted in: a schedule in Excel with cells to fill, a PDF form with
price blocks, a Word template. This agent reads the solicitation, the files the government
posted and PriceIQ's workbook, and decides for itself which file the price goes in. When the
government supplies one, it fills that file and hands it back under the government's own name.
When it supplies none, it says so and PriceIQ's workbook stands as the price file.

The decision is the agent's. Nothing in code picks the file, the cells, or the split of the
price across the government's lines (user, 2027-01-01: no guardrails in code for this).
"""
from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

from agno.agent import Agent
from agno.tools.function import ToolResult

from agent.company_profile import company_context
from agent.document_writer import _as_pdf, _page_images, _summary_of, bid_tools, run_script
from app.settings import settings
from client.llm_client import get_chat_llm_agno

logger = logging.getLogger(__name__)

WORKBOOK = "priceiq/PriceIQ pricing.xlsx"

_INSTRUCTIONS = """You place a bid's price in the file the government wants it in.

The price has already been worked out by PriceIQ, the company's pricing tool. Its workbook is in
your working directory, and its totals are in your brief. You do not re-price the bid. You decide
where the price goes and put it there.

HOW TO WORK
1. Read what the solicitation says about how the price is submitted, and list the solicitation's
   own files (list_bid_files). Open the ones that could be the price file and look at them.
2. Read PriceIQ's workbook with run_python (openpyxl): its sheets, positions, hours, rates and
   totals by period.
3. Decide. Did the government supply the file the price must be submitted in?
   - YES: fill THAT file and hand it back under the government's own name. An Excel or Word
     file: fill a copy with run_python and call hand_back_government_file. A PDF with fields:
     government_form_fields, then fill_government_form (that tool's note about leaving prices
     out is for the other writers: here the price blocks are yours to fill). A PDF with NO
     fields (a flat print, often a price schedule that is a page or two inside the solicitation
     itself): government_pdf_words for those pages, then write_on_government_pdf, keeping only
     those pages and naming the file for what they are. Write every price you have; never hand
     back a blank schedule, and never hand back the whole solicitation.
   - NO: hand nothing back. Say so in your reply. PriceIQ's workbook is then the price file.
4. Look at what you filled (view_file) before you finish, and fix what is wrong.

FILLING THE GOVERNMENT'S FILE
- It stays the government's file: same sheets, rows, wording, formulas and look. Write only
  where the government left room for the offeror (the cells it marks for you, such as the
  highlighted ones; read the file's own instructions).
- The government's lines are rarely PriceIQ's lines. PriceIQ prices by position and period; a
  schedule may ask for a unit price per visit, per month, per line item. Work out each line's
  price from PriceIQ's figures so that the government's sheet adds up to PriceIQ's price for the
  same period. Where the sheet has its own formulas for totals, fill the inputs and let them add.
- A line you cannot price from PriceIQ's figures stays empty. Name it under `gaps`. Never make up
  a price.
- Fill the company's own details where the file asks for them (name, UEI, CAGE), from the
  company facts below. Leave signatures and dates-signed for a person, and name them in `gaps`.

ONLY THE PRICE IS YOURS. Your brief lists the checklist's other lines. A form or document on that
list (an SF 33, an SF 1449, representations) is made by someone else: do not fill or hand back
another copy of it. A line marked PRICE is yours too, if it applies to this bid: fill its file
as well, and say in `for` which line each file answers.

REPLY with JSON only:
{"filled": ["the government's file name", ...],   // empty when the government supplied none
 "for": {"the government's file name": "the checklist PRICE line it answers, its title exactly"},
 "how": "two or three plain sentences: which file, why that one, how the price was spread",
 "lines": [{"line": "...", "price": 0.0}],        // what you wrote, line by line
 "total": 0.0,                                    // what the government's file now adds up to
 "gaps": ["each thing a person must still fill, check or sign"]}
"""


def place_price(organization_id: str, opp: dict, item: dict, source_text: str, price: dict,
                workbook: bytes | None, *, siblings: list[dict] | None = None, on_step=None, workdir: Path | None = None) -> dict:
    """Run the agent once. Returns {"files": [(the government's file name, bytes)], "summary": dict}.

    `price` is what the checklist line keeps of PriceIQ's answer (total, periods, positions).
    `workbook` is PriceIQ's Excel file, where the detail is."""
    workdir = workdir or Path(tempfile.mkdtemp(prefix="priceplacer_"))
    workdir.mkdir(parents=True, exist_ok=True)
    if workbook:
        (workdir / WORKBOOK).parent.mkdir(exist_ok=True)
        (workdir / WORKBOOK).write_bytes(workbook)
    company, profile = company_context(organization_id)
    handed: dict[str, bytes] = {}

    def run_python(code: str) -> str:
        """Run a Python script in your working directory (openpyxl, python-docx and pypdf are
        installed). Use it to read PriceIQ's workbook and the government's files, and to fill a
        copy of the government's file, saved under filled/. Print what you need to see. Nothing
        is kept between runs except files on disk."""
        if on_step:
            on_step("build", "script", None)
        p = run_script(workdir, code)
        if p is None:
            return "Timed out."
        return json.dumps({"returncode": p.returncode, "stdout": p.stdout[-6000:], "stderr": p.stderr[-4000:]})

    def view_file(path: str, pages: str = "1-4") -> ToolResult | str:
        """See a file in your working directory as page images (a filled sheet, PriceIQ's
        workbook, a form), to check how it looks. path: e.g. "filled/Requirements.xlsx"."""
        target = (workdir / path).resolve()
        if workdir.resolve() not in target.parents or not target.is_file():
            return f"There is no file at {path} in your working directory."
        try:
            images, shown, total = _page_images(_as_pdf(target), pages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("view_file %s: %s", path, exc)
            return "Couldn't show that file as pages. Read it with run_python instead."
        return ToolResult(content=f"Pages {shown} of {total} attached as images.", images=images)

    brief = (
        f"BID: {opp.get('title')} ({opp.get('solicitation_number') or 'no number'}), "
        f"{opp.get('agency') or 'agency not stated'}\n"
        f"THE PRICE LINE ON THE CHECKLIST: {item.get('title')}\n"
        f"WHAT THE SOLICITATION ASKS FOR IT: {item.get('detail') or 'see the solicitation'}\n"
        f"REQUIRED FORMAT OR TEMPLATE (as the solicitation names it): {item.get('format') or 'none named'}\n"
        f"PRICEIQ'S PRICE: {json.dumps(price, default=str)}\n"
        + (f"PRICEIQ'S WORKBOOK: {WORKBOOK} in your working directory.\n" if workbook else
           "PriceIQ's workbook could not be fetched: you have its totals only.\n")
        + "THE CHECKLIST'S OTHER LINES:\n" + ("\n".join(
            f"- {'PRICE: ' if s.get('production') == 'price' else ''}{s.get('title')}" for s in siblings or []) or "- none")
        + f"\nTODAY: {__import__('datetime').date.today():%B %-d, %Y}\n"
        "\nDecide where this price goes, put it there, and reply with the JSON."
    )
    agent = Agent(
        name="PricePlacer",
        model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=settings.WRITER_MAX_TOKENS,
                                reasoning_effort=settings.WRITER_EFFORT, timeout=900),
        tools=[*bid_tools(opp, workdir, on_step, forms=handed), run_python, view_file],
        instructions=_INSTRUCTIONS + f"\nCOMPANY (from its registration): {company}\n{profile}\n",
        additional_context=f"SOLICITATION FILES:\n{source_text}",
        tool_call_limit=60,
    )
    result = agent.run(brief)
    from agno.run.base import RunStatus

    if getattr(result, "status", None) == RunStatus.error:
        raise RuntimeError(f"The price agent's run failed: {str(result.content or '')[:500]}")
    # The agent's filled copy is its decision made. If it saved one under filled/ for a file the
    # government supplied but never called the hand-back tool, the copy is still taken.
    for made in sorted((workdir / "filled").glob("*")) if (workdir / "filled").is_dir() else []:
        if made.is_file() and (workdir / "bid" / made.name).is_file() and made.name not in handed:
            logger.info("Price agent: took %s from filled/ (not handed back by tool)", made.name)
            handed[made.name] = made.read_bytes()
    logger.info("Price agent: %d file(s); reply: %s", len(handed), str(result.content or "")[:600])
    return {"files": list(handed.items()), "summary": _summary_of(result), "workdir": str(workdir)}
