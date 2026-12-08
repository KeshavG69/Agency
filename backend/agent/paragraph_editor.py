"""Rewrite ONE paragraph of a drafted document, the way the person asked, in the file as it stands.

The person clicks a paragraph in the preview and says what to change ("shorter", "lead with the
Army contract", "this answers the wrong question"). Only that paragraph is rewritten: the rest of
the file — including anything people edited by hand — stays exactly as it is.

The new paragraph goes through the same gates as a full draft before it reaches the file (see
tasks/proposal_tasks.edit_paragraph_task): company facts proven against the library, the reword
pass, the number check and the industry-standard review.
"""
from __future__ import annotations

import json

from agno.agent import Agent
from pydantic import BaseModel, Field

from agent.company_profile import company_context
from agent.standards_reviewer import web_search_tool
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.library_tools import library_tools
from utils.structured import run_structured


class ParagraphEdit(BaseModel):
    paragraph: str = Field(description="The new paragraph, ready to go in the document")
    note: str = Field(description="One or two plain sentences TO THE PERSON: what you changed and why")


def _instructions(company: str, profile: str) -> str:
    schema = json.dumps(ParagraphEdit.model_json_schema(), separators=(",", ":"))
    return f"""\
You are the senior proposal writer for {company}, a government contractor. A person reviewing a
document you drafted picked ONE paragraph and told you what to change. Rewrite that paragraph only.

COMPANY PROFILE:
{profile}

RULES
- Do what the person asked, and keep everything else the paragraph did right: its point, its
  facts, its place in the section (it must still follow the paragraph before it and lead into the
  one after). Keep roughly its length unless asked to make it longer or shorter.
- If it starts with "{{Company}} Response:" (an RFI answer), keep that lead.
- Company facts are checked by code, sentence by sentence. The facts ALREADY in the paragraph were
  checked when it was written: keep them, and cite each as [[notes|5-30 words copied exactly from
  THE PARAGRAPH TO REWRITE]]. Add a new company fact only if the person asked for it; then search
  the library first and cite it as [[file id|5-30 words copied exactly from that file]].
- ONE company fact per sentence, with its own citation right after it. Never join facts from two
  files in one sentence: a citation must back everything its sentence claims.
- What the company WILL do for this bid is the approach, not a fact: write it with "will" and no
  citation. The solicitation's own figures (user counts, hours) need no citation.
- Code removes the markers, so each sentence must read fully without them. Never type a contract
  number, phone, email or dollar figure. A fact you don't have is [NEEDS: what is missing].
- Use only what is the current industry or government standard; check with search_web when unsure.
- Keep any [NEEDS: …] or [CHECK: …] marker that is still true; drop one only if you resolved it.
- Plain proposal prose: no markdown, no headings, no lists unless the paragraph was one. Never use
  robust, seamless, leverage, cutting-edge, best-in-class, holistic, synergy.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def rewrite_paragraph(organization_id: str, item: dict, paragraph: str, instruction: str,
                      heading: str, before: str, after: str, solicitation: str,
                      employee_email: str | None = None, on_search=None, voice: str = "") -> ParagraphEdit:
    company, profile = company_context(organization_id)

    def build() -> Agent:
        return Agent(
            name="ParagraphEditor",
            # One paragraph needs no long think: with reasoning on it spent 90s before its first
            # search (2026-12-03). The rules above and the checks after it carry the quality.
            model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=8000, timeout=180),
            tools=[*library_tools(organization_id, employee_email, on_call=on_search),
                   web_search_tool(lambda q: on_search and on_search("web", q, None), limit=4)],
            instructions=_instructions(company, profile) + (f"\n\n{voice}" if voice else ""),
            additional_context=(f"SOLICITATION (excerpt):\n{(solicitation or '')[:40000]}"),
        )

    message = (f"DOCUMENT: {item.get('title')}\n"
               f"WHAT IT MUST CONTAIN: {item.get('detail') or 'see the solicitation'}\n"
               f"SECTION: {heading or '(none)'}\n\n"
               f"THE PARAGRAPH BEFORE:\n{before or '(none)'}\n\n"
               f"THE PARAGRAPH TO REWRITE:\n{paragraph}\n\n"
               f"THE PARAGRAPH AFTER:\n{after or '(none)'}\n\n"
               f"WHAT THE PERSON ASKED:\n{instruction}\n\nReturn the JSON.")
    return run_structured(build, message, ParagraphEdit, label=f"Paragraph {str(item.get('title'))[:40]}",
                          max_attempts=2)
