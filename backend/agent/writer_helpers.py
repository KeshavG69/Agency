"""Helpers the Proposal Writer can start on its own — sub-agents, the way Claude Code uses them.

WHY (Rajesh, 2026-12-01). One writer answering a whole RFI in one pass gives each question a
fraction of its attention: answers came out generic ("10th grade English") and some didn't answer
the question. Rajesh gets good answers by working one question at a time with a specific prompt.

WHAT. The writer gets one tool, `start_helpers`. It decides for itself whether to use it, how many
helpers to start, and what to give each (the user's choice, 2026-12-03: the writer decides, no
fixed pipeline and no limits). Each helper is its own agent with the company library and the web,
researches its one task, and drafts that part with the same evidence rules as the writer. All the
helpers in one call run at the same time; their drafts come back to the writer, which edits them
into one document — like a proposal manager editing section writers' drafts.

Everything a helper writes then goes through the same checks as the writer's own text (fact
check, reword, numbers, industry standard), because it ends up in the writer's document.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from agno.agent import Agent

from agent.standards_reviewer import web_search_tool
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.library_tools import library_tools

logger = logging.getLogger(__name__)


def _instructions(company: str, profile: str) -> str:
    return f"""\
You are a senior proposal writer for {company}, a government contractor, working on ONE part of a
document for a live bid. The lead writer gave you a task: research it properly, then draft that
part. Your draft goes back to the lead writer, who edits all the parts into one document.

COMPANY PROFILE:
{profile}

HOW TO WORK
- Research before writing. Search the company library (past performance, resumes, approach
  documents) with several specific queries, not one generic one. Search the web for what is
  current and specific to THIS agency, program and topic: the standards, systems and practices an
  evaluator expects to see today.
- Answer exactly what the task asks, starting with a sentence that answers it directly. Be
  specific: name the system, the standard, the step, the measure. No filler.
- Every company fact (a past result, a customer, a number, a tool used before) must come from the
  library: put [[file id|5-30 words copied exactly from that file]] right after the sentence that
  states it. The marker is proof, removed later, so the sentence must read fully without it. A fact
  you don't have is [NEEDS: what is missing]. Never invent a contract, person, figure or date.
- What the company WILL do is the approach: write it with "will", no citation needed.
- Use only what is the current industry or government standard for this work.
- Plain prose, no markdown, no headings unless the task asks for them. Keep to the word budget the
  task gives.

Reply with the draft only: no preamble, no notes to the lead writer."""


def helper_tool(organization_id: str, employee_email: str | None, company: str, profile: str,
                context: str, on_event: Callable | None = None) -> Callable:
    """`start_helpers(tasks)` for the writer. `on_event(kind, text, n)` reports to the chat:
    ("helper", task, number) when a helper starts, and its searches as ("<kind>@<number>", query, hits)."""
    started = {"n": 0}

    def tell(kind: str, text: str, n) -> None:
        if on_event:
            try:
                on_event(kind, text, n)
            except Exception:  # noqa: BLE001 — the chat must never break the work
                pass

    def run_one(number: int, task: str) -> str:
        def searched(kind: str, query: str, hits) -> None:
            tell(f"{kind}@{number}", query, hits)

        agent = Agent(
            name=f"WriterHelper{number}",
            model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=32000,
                                    reasoning_effort="low", timeout=300),
            tools=[*library_tools(organization_id, employee_email, on_call=searched),
                   web_search_tool(lambda q: searched("web", q, None), limit=10_000)],
            instructions=_instructions(company, profile),
            additional_context=context,
        )
        try:
            result = agent.run(task)
            text = (getattr(result, "content", None) or "").strip()
            return text or "(The helper returned nothing for this task. Write it yourself.)"
        except Exception:  # noqa: BLE001
            logger.exception("Writer helper %d failed", number)
            return "(This helper failed. Write this part yourself.)"

    def start_helpers(tasks: list[str]) -> str:
        """Start helpers that research and draft parts of this document AT THE SAME TIME, then
        return all their drafts to you. Use it when the document has several distinct questions or
        sections that each deserve their own research and full attention (an RFI's questions, the
        sections of a volume). You decide how many and how to split the work; do short, simple
        parts yourself.

        Args:
            tasks: One entry per helper. Each must stand on its own, because the helper sees only
                it (and the solicitation): the exact question or section to answer, as the
                solicitation words it, with its number; what to research and cover (systems,
                standards, the agency's context, which past work to look for); and a word budget.

        Returns:
            Each helper's draft, in the order given, with its [[file|quote]] citations. Edit them
            into one document: keep the citations, remove repetition, make it one voice."""
        tasks = [t.strip() for t in (tasks or []) if t and t.strip()]
        if not tasks:
            return "No tasks given."
        numbered = []
        for task in tasks:
            started["n"] += 1
            numbered.append((started["n"], task))
            tell("helper", task, started["n"])
        with ThreadPoolExecutor(max_workers=len(numbered)) as pool:
            drafts = list(pool.map(lambda nt: run_one(*nt), numbered))
        logger.info("Writer helpers: %d draft(s) back", len(drafts))
        return "\n\n".join(f"=== HELPER {n}: {task[:200]}\n{draft}" for (n, task), draft in zip(numbered, drafts))

    return start_helpers
