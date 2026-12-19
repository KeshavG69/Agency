"""Pair a fresh reading of the requirements with the checklist it replaces.

A re-read (an amendment, a new file, a person pressing Re-read) names the same documents a little
differently each time: "Personnel and Facilities" becomes "Personnel and Facilities (Attachment 2)".
Matching on the exact title then lost the pairing, and the drafts stayed on an old item flagged
"dropped" beside a new empty one. Exact titles still pair first (free); whatever is left is asked
of Jev, a decision model: which earlier item is the same document, or none.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_MIN_PROBABILITY = 0.6  # below this, an unsure pairing is worse than none


def _key(title: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _describe(item: dict) -> str:
    bits = [item.get("title") or "", f"kind: {item.get('kind')}" if item.get("kind") else "",
            f"format: {item.get('format')}" if item.get("format") else "",
            f"asked for in: {item.get('source_ref')}" if item.get("source_ref") else ""]
    return "; ".join(b for b in bits if b)


def pair(new_items: list[dict], old_items: list[dict]) -> dict[int, dict]:
    """{index in new_items: the old item it continues}. Each old item is used at most once."""
    pairs: dict[int, dict] = {}
    by_key: dict[str, dict] = {}
    for o in old_items:
        by_key.setdefault(_key(o.get("title")), o)
    used: set[int] = set()
    for i, n in enumerate(new_items):
        o = by_key.get(_key(n.get("title")))
        if o is not None and id(o) not in used:
            pairs[i], _ = o, used.add(id(o))

    rest_new = [i for i in range(len(new_items)) if i not in pairs]
    rest_old = [o for o in old_items if id(o) not in used]
    if not rest_new or not rest_old:
        return pairs
    try:
        from client.jev import decide

        options = {f"earlier_{j + 1}": f"The earlier item: {_describe(o)}" for j, o in enumerate(rest_old)}
        options["none"] = "None of the earlier items: this is a different required document"
        state = {"new_items": {f"new_{i + 1}": _describe(new_items[i]) for i in rest_new},
                 "earlier_items": {k[len('earlier_'):]: v for k, v in options.items() if k != "none"}}
        questions = {f"new_{i + 1}": {
            "type": "choice",
            "instructions": f"Is the new checklist item new_{i + 1} the same required document as one of "
                            "the earlier items (same submission, possibly worded differently)? Which one?",
            "criteria": options,
        } for i in rest_new}
        answers = decide(state, questions)
    except Exception:  # noqa: BLE001 — no pairing is the old, safe behaviour
        logger.warning("Requirement matching by Jev failed; keeping exact-title pairs only", exc_info=True)
        return pairs

    # Most confident first, so two new items can't both claim one earlier item.
    candidates = []
    for i in rest_new:
        a = answers.get(f"new_{i + 1}") or {}
        choice = a.get("choice")
        prob = (a.get("probabilities") or {}).get(choice, a.get("confidence") or 0)
        if choice and choice != "none" and prob >= _MIN_PROBABILITY:
            candidates.append((prob, i, rest_old[int(choice.split("_")[1]) - 1]))
    for prob, i, o in sorted(candidates, key=lambda c: -c[0]):
        if i not in pairs and id(o) not in used:
            pairs[i] = o
            used.add(id(o))
    return pairs
