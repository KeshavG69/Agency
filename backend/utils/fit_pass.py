"""Fit a written draft to the solicitation's page limit.

The writer is given a word budget, but a table-heavy volume still overruns it: on 2026-12-10 a
15-page staffing volume came back at 21 pages. Over the limit, the government can stop reading
or reject the volume, so "needs trimming" in a review list isn't enough.

When the rendered file is over, a model shortens the prose passages (never the tables, headings
or code-filled references) and code checks every shortened passage before using it: the review
markers stay, no number, identifier or acronym appears that wasn't there, run-in labels stay,
and a passage only gets shorter. A passage that fails keeps its old wording. At most two rounds.

Runs after grounding and before the reword pass, so the final wording still goes through it.
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from typing import Callable

from agno.agent import Agent
from pydantic import BaseModel, field_validator

from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.rewrite_pass import _ACRONYM, _BANNED, _IDENT, _LABEL, _MARKER, _NUMBER, _slots
from utils.structured import run_structured

logger = logging.getLogger(__name__)

_WORDS_PER_PAGE = 420
_MIN_WORDS = 14       # shorter passages are left alone: little to gain, easy to break
_BATCH_WORDS = 1200  # a 3,000-word batch came back empty from Sonnet (2026-12-10)
_FLOOR = 0.45         # never ask for more than a 55% cut of any passage


class _Cut(BaseModel):
    passages: list[str]

    @field_validator("passages", mode="before")
    @classmethod
    def _texts(cls, v):
        """Sonnet answers in the shape it was given ({"text", "target_words"}): take the text."""
        if isinstance(v, list):
            return [x.get("text") or x.get("passage") or "" if isinstance(x, dict) else x for x in v]
        return v


_SYSTEM = """\
You shorten passages of a government proposal so the volume fits its page limit.
You get a JSON list of passages, each with a target word count. Return {"passages": ["…", "…"]}:
a list of plain strings, exactly one shortened passage per input, in the same order.

- Cut, merge and tighten. Never add a fact, claim, name, number, date or commitment.
- Keep every commitment the government can hold the company to (what it will do, by when, how
  it is checked). Cut restatement of the solicitation, repetition, scene-setting and filler first.
- Keep every [NEEDS: …] and [CHECK: …] marker exactly, character for character.
- Keep every number, contract number, acronym and name you keep exactly as written; drop one
  only if the whole sentence it belongs to goes.
- A passage that starts with a run-in label ("Label: …") keeps that label.
- Plain text only: no markdown, no bullets, no quotes around the passage.
- Aim at the target; slightly under is fine, over is not."""


def rejected(old: str, new: str) -> str | None:
    """Why `new` can't replace `old`, or None when it can."""
    if not isinstance(new, str) or not new.strip():
        return "empty"
    if any(x in new for x in ("[[", "]]", "§", "**")):
        return "debris"
    if len(new.split()) >= len(old.split()):
        return "not shorter"
    if Counter(_MARKER.findall(old)) != Counter(_MARKER.findall(new)):
        return "marker changed"
    rest_old, rest_new = _MARKER.sub("", old), _MARKER.sub("", new)
    if Counter(_NUMBER.findall(rest_new)) - Counter(_NUMBER.findall(rest_old)):
        return "number added"
    if Counter(_IDENT.findall(rest_new)) - Counter(_IDENT.findall(rest_old)):
        return "identifier added"
    if set(_ACRONYM.findall(rest_new)) - set(_ACRONYM.findall(rest_old)):
        return "acronym added"
    low_old, low_new = old.lower(), new.lower()
    if any(b in low_new and b not in low_old for b in _BANNED):
        return "banned word"
    label = _LABEL.match(old)
    if label and not new.lstrip().startswith(label.group(1) + ":"):
        return "label changed"
    return None


def _call(items: list[dict], voice: str) -> list[str] | None:
    words = sum(len(i["text"].split()) for i in items)

    def build():
        return Agent(
            name="PageFit",
            model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=max(6000, int(words * 4)),
                                    timeout=300),
            instructions=_SYSTEM + (f"\n\nKeep the company's voice:\n{voice[:3000]}" if voice else ""),
        )

    try:
        got = run_structured(build, json.dumps({"passages": items}, ensure_ascii=False), _Cut,
                             label="Page fit", max_attempts=2)
    except Exception as exc:  # noqa: BLE001 — a failed batch keeps the old wording
        logger.warning("Page fit: batch of %d failed: %s", len(items), exc)
        return None
    return got.passages if len(got.passages) == len(items) else None


def fit_document(doc, measure: Callable[[], int], limit: int | None, voice: str = "") -> int:
    """Shorten `doc` in place until `measure()` (pages of the rendered file) is within `limit`.
    Returns the final page count."""
    pages = measure()
    if not limit:
        return pages
    for round_ in range(2):
        if pages <= limit:
            break
        slots = [s for s in _slots(doc) if len(_MARKER.sub("", s[0]).split()) >= _MIN_WORDS]
        prose = sum(len(t.split()) for t, _ in slots)
        if not prose:
            break
        # Tables don't shrink, so the cut comes out of the prose; 15% over to land under.
        cut = (pages - limit) * _WORDS_PER_PAGE * 1.15
        ratio = max(_FLOOR, (prose - cut) / prose)
        batches: list[list[int]] = [[]]
        n = 0
        for i, (t, _) in enumerate(slots):
            if batches[-1] and n + len(t.split()) > _BATCH_WORDS:
                batches.append([])
                n = 0
            batches[-1].append(i)
            n += len(t.split())
        kept = refused = 0
        for b in batches:
            items = [{"text": slots[i][0], "target_words": max(8, math.floor(len(slots[i][0].split()) * ratio))}
                     for i in b]
            got = _call(items, voice)
            if got is None:
                continue
            for i, new in zip(b, got):
                new = re.sub(r"\s+", " ", (new or "")).strip()
                why = rejected(slots[i][0], new)
                if why:
                    refused += 1
                    continue
                slots[i][1](new)
                kept += 1
        before, pages = pages, measure()
        logger.info("Page fit round %d: %d -> %d pages (limit %d), %d shortened, %d refused",
                    round_ + 1, before, pages, limit, kept, refused)
        if pages >= before:
            break
    return pages
