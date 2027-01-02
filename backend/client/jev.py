"""Jev (TypeSafe's decision model) through OpenRouter's Decisions API.

Jev answers typed questions about a `state` with probabilities, not prose: `noul` (yes/no →
probability of yes), `choice` (one option + a probability per option) and `score`. It is a
classifier, priced per input token only (fractions of a cent per call), so we use it where the
answer is a decision: is this the same document, does this evidence settle that point.
"""
from __future__ import annotations

import logging
import time

import httpx

from app.settings import settings

logger = logging.getLogger(__name__)

_URL = "https://openrouter.ai/api/v1/decisions"
_RETRY = {429, 500, 502, 503, 504}


def decide(state: dict | str, questions: dict, *, attempts: int = 3, timeout: float = 60.0) -> dict:
    """{question_id: answer} for one Decisions request. Raises after the last failed attempt:
    callers decide what a missing answer means (usually: keep the old behaviour)."""
    return ask(state, questions, attempts=attempts, timeout=timeout)[0]


def ask(state: dict | str, questions: dict, *, attempts: int = 3, timeout: float = 60.0) -> tuple[dict, dict]:
    """`decide`, plus the request's usage ({input_tokens, cost, ...}) for callers that keep to a
    token limit."""
    body = {"model": settings.JEV_MODEL, "state": state, "questions": questions}
    headers = {"Authorization": f"Bearer {settings.OPENROUTER_API_KEY}"}
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            r = httpx.post(_URL, headers=headers, json=body, timeout=timeout)
            if r.status_code in _RETRY and attempt < attempts:
                time.sleep(float(r.headers.get("Retry-After") or 2 * attempt))
                continue
            r.raise_for_status()
            body_out = r.json() or {}
            return body_out.get("answers") or {}, body_out.get("usage") or {}
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < attempts:
                time.sleep(2 * attempt)
    logger.warning("Jev decision failed: %s", last)
    raise last  # type: ignore[misc]
