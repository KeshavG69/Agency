"""What a subcontractor's own documents say about it, as facts the writers may use.

A person uploads the company's capability statement, past performance sheets, resumes and the
like. One cheap model reads them and lists what they state. Then code checks every fact: the
words quoted as proof must be in the file they are said to come from, or the fact is dropped.
Nothing about a partner reaches a proposal unless it is in their own file, on SAM.gov, or in the
government's award records.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Literal

from agno.agent import Agent
from pydantic import BaseModel, Field

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

Kind = Literal["capability", "past_contract", "certification", "person", "fact"]
PER_FILE = 40_000   # characters of one file the model is shown
ALL_FILES = 160_000


class Fact(BaseModel):
    kind: Kind = Field(description="capability: something the company does or sells. past_contract: work it did "
                                   "for a named customer. certification: a certification, clearance, contract "
                                   "vehicle or registration it holds. person: a named member of staff and their "
                                   "role. fact: anything else worth saying (size, locations, years in business).")
    text: str = Field(description="The fact as one plain sentence, with its numbers, names and dates.")
    file: str = Field(description="The exact name of the file it comes from, as given in the FILES list.")
    quote: str = Field(description="The words in that file that prove it, copied exactly, 5 to 40 words.")
    verified: bool = False


class Profile(BaseModel):
    summary: str = Field(default="", description="Two or three sentences on who this company is, using only the files.")
    facts: list[Fact] = Field(default_factory=list, description="Up to 40 facts, the most useful for a proposal first.")


_INSTRUCTIONS = """You read a company's own documents and list what they state about the company.
The company is a subcontractor on a government proposal, and what you list will be written into
that proposal, so a wrong or invented fact does real harm.

Rules:
- Only what the files say. Never add what you know or assume about the company.
- Every fact needs a quote copied exactly from its file. If you cannot quote it, leave it out.
- Keep the numbers, contract numbers, customer names, dates and ratings exactly as written.
- Prefer past contracts (customer, what was done, value, dates), certifications and clearances,
  concrete capabilities, and named key staff. Skip marketing phrases that state nothing.
- A file with nothing usable gets no facts. An empty list is a fine answer.
Return one JSON object that matches this schema exactly: the same field names, and no others.
Leave `verified` false; it is set by a check after you.
SCHEMA:
""" + json.dumps(Profile.model_json_schema(), separators=(",", ":"))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def prove(profile: Profile, docs: list[dict]) -> int:
    """Keep only the facts whose quote is in the file they name. Returns how many were dropped."""
    by_name = {d["name"]: _norm(d.get("text") or "") for d in docs}
    kept = []
    for f in profile.facts:
        text, quote = by_name.get(f.file), _norm(f.quote)
        if text and len(quote.split()) >= 4 and quote in text:
            f.verified = True
            kept.append(f)
    dropped = len(profile.facts) - len(kept)
    profile.facts = kept
    return dropped


def build_profile(name: str, docs: list[dict]) -> tuple[Profile, int]:
    """(the checked profile, how many unproven facts were dropped). `docs` are {name, text}."""
    docs = [d for d in docs if (d.get("text") or "").strip()]
    if not docs:
        return Profile(), 0
    files, room = [], ALL_FILES
    for d in docs:
        part = d["text"][:min(PER_FILE, room)]
        room -= len(part)
        files.append(f"=== FILE: {d['name']} ===\n{part}")
        if room <= 0:
            break

    def agent() -> Agent:
        return Agent(name="SubcontractorProfile",
                     model=get_chat_llm_agno(model=settings.LIBRARY_MODEL, max_tokens=12000, timeout=300),
                     instructions=_INSTRUCTIONS)

    profile = run_structured(agent, f"COMPANY: {name}\n\nFILES:\n" + "\n\n".join(files) + "\n\nReturn the JSON.",
                             Profile, label=f"Subcontractor profile {name[:40]}", max_attempts=2)
    dropped = prove(profile, docs)
    if not profile.facts:
        profile.summary = ""  # a summary with nothing proven under it is only the model's word
    if dropped:
        logger.info("Subcontractor profile %s: dropped %d unproven fact(s)", name[:40], dropped)
    return profile, dropped
