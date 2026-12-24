"""The company's own voice — learned from the proposals it wrote, so its new documents sound like it.

WHY (Parth, 2026-12-08). The writer wrote correct but generic prose. A company's proposals have a
recognisable way of writing: how it names itself, how an answer opens ("Nexagen Response:"), bold
run-in labels, sentence length, its own terms. Parth wants the writer to learn that from the
library the company already has, and use it.

HOW
  1. learn   — an agent reads excerpts of the company's own proposals and technical write-ups in the
               Library and writes a VoiceProfile: traits, each with example quotes from the files.
               Code keeps only examples it finds in those files (the same proof gate as everywhere),
               and drops a trait left with none. Stored on the organization, rebuilt when the set
               of proposals changes.
  2. write   — the writer gets the profile, the admin's own notes ("we never say 'leverage'") and
               2-3 real paragraphs from those proposals closest to the document being written.
  3. reword  — the AI-wording pass rewords toward the same voice (utils/rewrite_pass.py).
  4. check   — check_voice() flags paragraphs that read unlike the samples.

Voice is style only. Facts still come only from the proof-checked library, and the
industry-standard check still runs: an old proposal's wording is copied, never its outdated terms.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone

from agno.agent import Agent
from pydantic import BaseModel, Field

from agent.library_agent import _tokens
from agent.requirements_agent import _quoted
from app.settings import DEFAULT_TEXT_MODEL, settings
from client.llm_client import get_chat_llm_agno
from utils.structured import run_structured

logger = logging.getLogger(__name__)

# What the company WROTE (not what it received or signed): where its voice lives.
VOICE_CATEGORIES = ("past_proposal", "technical_approach", "management_plan", "capability_statement")
MAX_SAMPLES = 12
EXCERPT_CHARS = 6000
MIN_SAMPLES = 2  # below this there's no voice to learn, only one document's habits


class Trait(BaseModel):
    trait: str = Field(description="One habit of how this company writes, in plain words, as an "
                                   "instruction to a writer: 'Open each RFI answer with \"Nexagen "
                                   "Response:\" in bold'")
    examples: list[str] = Field(default_factory=list,
                                description="1-3 short quotes (5-30 words) copied EXACTLY from the "
                                            "samples that show it")


class VoiceProfile(BaseModel):
    summary: str = Field(description="Two or three sentences: how this company sounds on paper")
    self_reference: str = Field("", description="How it names itself and its people: 'Nexagen', "
                                                "'our team', 'we'; what it avoids")
    traits: list[Trait] = Field(default_factory=list, description="5-10 habits, the strongest first")
    terms: list[str] = Field(default_factory=list,
                             description="Phrases and terms it uses again and again for its own work")
    avoid: list[str] = Field(default_factory=list,
                             description="What its writing never does (marketing words, first person "
                                         "singular, …), only when the samples show it")
    by_document: dict[str, str] = Field(default_factory=dict, description=(
        "How it changes by document type, when the samples show it: keys like 'rfi', "
        "'technical_volume', 'past_performance', 'white_paper'; one or two sentences each"))


# ---- which documents ---------------------------------------------------------------------------

# Collecct's own review markers: a file carrying them is one of our drafts, not the company's voice.
_OUR_MARKERS = re.compile(r"\[(?:NEEDS|CHECK):")


def _generated_ids() -> set[str]:
    """Storage ids of every file Collecct itself wrote. Drafts saved to the bid folder come back
    in as library files; learning from them would teach the writer to copy itself (seen
    2026-12-09: the first profile learned our [NEEDS] markers as the company's habit)."""
    from client.mongo import mongo_db

    return {d["sharepoint_item_id"] for d in mongo_db()["documents"].find(
        {"agent_id": {"$in": ["proposal_writer", "capture", "capture_agent"]},
         "sharepoint_item_id": {"$exists": True}}, {"sharepoint_item_id": 1}) if d.get("sharepoint_item_id")}


def _samples(organization_id: str) -> list[dict]:
    from client.library_store import get_library_store

    ours = _generated_ids()
    rows = [r for r in get_library_store().analysed(organization_id, categories=VOICE_CATEGORIES)
            if r.get("item_id") not in ours]
    # Proposals first (that's the voice the writer needs), newest first within each.
    rank = {c: i for i, c in enumerate(VOICE_CATEGORIES)}
    rows.sort(key=lambda r: (rank.get(r.get("category"), 9),
                             -(r.get("analysed_at") or datetime.min).timestamp()
                             if isinstance(r.get("analysed_at"), datetime) else 0))
    return rows[:MAX_SAMPLES]


def signature(rows: list[dict]) -> str:
    """Changes when the set of sample documents (or a version of one) changes."""
    key = "|".join(sorted(f"{r.get('item_id')}:{r.get('version') or ''}" for r in rows))
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _excerpt(text: str) -> str:
    """A slice from the body, not the cover page: skip the first fifth when there's room."""
    text = re.sub(r"\n{3,}", "\n\n", text or "")
    if len(text) <= EXCERPT_CHARS:
        return text
    start = min(len(text) // 5, len(text) - EXCERPT_CHARS)
    return text[start:start + EXCERPT_CHARS]


# ---- learn -------------------------------------------------------------------------------------

def _instructions() -> str:
    schema = json.dumps(VoiceProfile.model_json_schema(), separators=(",", ":"))
    return f"""\
You study how ONE government contractor writes, from excerpts of proposals and write-ups it wrote
itself. Describe its VOICE so another writer can sound exactly like it: not what it says (its
facts, contracts and claims are handled elsewhere), but HOW it writes.

Look for: how it names itself and its people; how sections and answers open (labels such as
"<Company> Response:", bold run-in headings like "DevSecOps Pipeline:", "Assumption 1:"); sentence
length and rhythm; active or passive; how formal; how it states benefit to the customer; numbered
figures or tables it refers to; recurring phrases and its own terms; what it never does.

RULES
- Every trait must be visible in the samples. Give 1-3 examples per trait, each 5-30 words copied
  EXACTLY from the samples, character for character. Code checks them and drops any it can't find.
- Write traits as instructions to a writer ("Open each answer with …", "Keep sentences under …").
- Report the house style, not one document's quirk: a trait should show in more than one sample.
- Ignore outdated content (old standards, old system names): that is content, not voice.
- Ignore review markers in square brackets ([NEEDS: …], [CHECK: …], [TBD]): they are notes, not
  the company's writing.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def build_voice_profile(organization_id: str, save: bool = True) -> dict | None:
    """Learn the voice and store it on the organization. None when there aren't enough samples."""
    from client.library_store import get_library_store

    rows = _samples(organization_id)
    store = get_library_store()
    got = store.source_texts(organization_id, [r["item_id"] for r in rows])  # one query, not one per sample
    texts = [(r, got.get(r["item_id"])) for r in rows]
    # A file full of our own review markers is one of our drafts, whoever saved it where.
    texts = [(r, t) for r, t in texts if t and len(t.strip()) > 800 and len(_OUR_MARKERS.findall(t)) < 3]
    if len(texts) < MIN_SAMPLES:
        logger.info("Voice: org %s has %d usable sample(s); not enough to learn from", organization_id, len(texts))
        if save:  # a profile learned from documents that are gone (or were ours) must not linger
            _clear(organization_id)
        return None
    blocks = "\n\n".join(f"=== SAMPLE {i + 1}: {r.get('name')} ({r.get('category')})\n{_excerpt(t)}"
                         for i, (r, t) in enumerate(texts))
    profile = run_structured(
        lambda: Agent(name="VoiceProfiler",
                      model=get_chat_llm_agno(model=settings.VOICE_MODEL, max_tokens=16000,
                                              reasoning_effort="low", timeout=300),
                      instructions=_instructions()),
        f"SAMPLES ({len(texts)} documents the company wrote):\n\n{blocks}\n\nReturn the JSON.",
        VoiceProfile, label=f"Voice {organization_id}", max_attempts=2)
    # The proof gate: an example is kept only if it is in the samples; a trait with none is dropped.
    corpus = _tokens(" ".join(t for _, t in texts))
    kept = []
    for t in profile.traits:
        t.examples = [e for e in t.examples if _quoted(e, corpus)][:3]
        if t.examples:
            kept.append(t)
    profile.traits = kept
    doc = {
        "profile": profile.model_dump(),
        "samples": [{"item_id": r["item_id"], "name": r.get("name"), "category": r.get("category")}
                    for r, _ in texts],
        "signature": signature(rows),
        "built_at": datetime.now(timezone.utc),
    }
    if save:
        _save(organization_id, doc)
    logger.info("Voice: org %s learned %d trait(s) from %d sample(s)", organization_id, len(kept), len(texts))
    return doc


def _save(organization_id: str, doc: dict) -> None:
    from bson import ObjectId

    from client.mongo import mongo_db

    mongo_db()["organizations"].update_one({"_id": ObjectId(organization_id)}, {"$set": {"voice": doc}})


def _clear(organization_id: str) -> None:
    from bson import ObjectId

    from client.mongo import mongo_db

    mongo_db()["organizations"].update_one({"_id": ObjectId(organization_id)}, {"$unset": {"voice": ""}})


def stored_voice(organization_id: str) -> dict:
    """{"voice": the learned profile or None, "notes": the admin's own words}."""
    from bson import ObjectId

    from client.mongo import mongo_db

    try:
        org = mongo_db()["organizations"].find_one({"_id": ObjectId(organization_id)},
                                                   {"voice": 1, "settings.voice_notes": 1}) or {}
    except Exception:  # noqa: BLE001
        return {"voice": None, "notes": ""}
    return {"voice": org.get("voice"), "notes": ((org.get("settings") or {}).get("voice_notes") or "").strip()}


def current_voice(organization_id: str, rebuild: bool = True) -> dict:
    """The stored voice, rebuilt first when the company's proposals changed since it was learned.
    Never raises: a writer without a voice still writes."""
    got = stored_voice(organization_id)
    if not rebuild:
        return got
    try:
        rows = _samples(organization_id)
        voice = got.get("voice")
        if not voice or voice.get("signature") != signature(rows):
            got["voice"] = build_voice_profile(organization_id) if len(rows) >= MIN_SAMPLES else None
            if got["voice"] is None and voice:
                _clear(organization_id)
    except Exception:  # noqa: BLE001
        logger.exception("Voice: couldn't refresh the profile for %s", organization_id)
    return got


# ---- use ---------------------------------------------------------------------------------------

def voice_text(voice: dict | None, notes: str = "", doc_kind: str | None = None) -> str:
    """The profile as instructions for a writer. "" when there is none."""
    p = (voice or {}).get("profile") or {}
    lines = []
    if p:
        lines.append(p.get("summary", ""))
        if p.get("self_reference"):
            lines.append(f"Self-reference: {p['self_reference']}")
        for t in p.get("traits") or []:
            ex = "; ".join(f'"{e}"' for e in (t.get("examples") or [])[:2])
            lines.append(f"- {t.get('trait')}" + (f"  e.g. {ex}" if ex else ""))
        if p.get("terms"):
            lines.append("Its own terms: " + ", ".join(p["terms"][:20]))
        if p.get("avoid"):
            lines.append("It never: " + "; ".join(p["avoid"][:10]))
        by = p.get("by_document") or {}
        if by:
            pick = {k: v for k, v in by.items() if doc_kind and doc_kind.split("_")[0] in k} or by
            lines += [f"In a {k.replace('_', ' ')}: {v}" for k, v in pick.items()]
    if notes:
        lines.append(f"FROM THE COMPANY ITSELF (these win over anything above): {notes}")
    return "\n".join(x for x in lines if x).strip()


_PARA = re.compile(r"\n\s*\n")


def _own_voice(paragraph: str, short: str) -> bool:
    """Written as the company: it names the company, or opens with "We"/"Our". A teaming
    partner's section inside the company's proposal ("Comtech has been… We supported…") says
    "we" too, but never the company's name."""
    words = _tokens(paragraph).split()
    if short and short.lower() in words:
        return True
    return bool(words) and words[0] in ("we", "our") and not re.search(r"\b[A-Z][a-z]+[A-Z]\w*\b|\b[A-Z]{3,}\b has\b", paragraph[:60])


def example_paragraphs(organization_id: str, topic: str, voice: dict | None, n: int = 3) -> list[str]:
    """Real paragraphs from the company's own proposals closest to `topic` (most shared words),
    at most one per document, for the writer to imitate. Style only: their facts aren't proven."""
    from client.library_store import get_library_store

    ids = [s["item_id"] for s in (voice or {}).get("samples") or []]
    if not ids or not topic:
        return []
    want = {w for w in _tokens(topic).split() if len(w) > 3}
    from agent.company_profile import company_context
    from utils.brand import short_name

    try:
        short = short_name(company_context(organization_id)[0])
    except Exception:  # noqa: BLE001
        short = ""
    store, best = get_library_store(), []
    got = store.source_texts(organization_id, ids)  # one query, not one per file
    for iid in ids:
        text = got.get(iid) or ""
        cands = [p.strip() for p in _PARA.split(text) if 250 <= len(p.strip()) <= 1400
                 and not re.search(r"\|\s*\|", p) and p.count("\n") < 6
                 and not _OUR_MARKERS.search(p) and _own_voice(p, short)]
        scored = [(len(want & set(_tokens(p).split())), p) for p in cands]
        scored = [s for s in scored if s[0] >= 2]
        if scored:
            best.append(max(scored, key=lambda s: s[0]))
    best.sort(key=lambda s: -s[0])
    return [re.sub(r"\s+", " ", p) for _, p in best[:n]]


def writer_block(organization_id: str, topic: str, doc_kind: str | None = None) -> tuple[str, int]:
    """(the voice section for the writer's instructions, how many documents it was learned from)."""
    got = current_voice(organization_id)
    voice, notes = got.get("voice"), got.get("notes") or ""
    text = voice_text(voice, notes, doc_kind)
    if not text:
        return "", 0
    examples = example_paragraphs(organization_id, topic, voice)
    out = ("THE COMPANY'S OWN VOICE. Write the way this company writes, learned from proposals it "
           "wrote itself. This is HOW to write, never WHAT is true: take no fact from it. Where it "
           "says the company backs claims with figures, use only figures proven from the library "
           "(the evidence rules above still decide every fact).\n" + text)
    if examples:
        out += ("\n\nHOW IT ACTUALLY READS (paragraphs from its own past proposals, for style only; "
                "their facts are not proven, so don't reuse them):\n" + "\n".join(f"> {e}" for e in examples))
    return out, len((voice or {}).get("samples") or [])


# ---- check -------------------------------------------------------------------------------------

class VoiceCheck(BaseModel):
    off_voice: list[str] = Field(default_factory=list, description=(
        "Paragraphs of the draft that read clearly unlike the company's voice, each as its first "
        "8-15 words copied exactly. Empty when the draft sounds like the company."))


def check_voice(doc, voice_section: str) -> list[str]:
    """Lines for the reviewer: paragraphs that don't sound like the company. Never raises."""
    if not voice_section:
        return []
    from agent.proposal_writer import document_text

    try:
        draft = document_text(doc)
        got = run_structured(
            lambda: Agent(name="VoiceCheck",
                          model=get_chat_llm_agno(model=DEFAULT_TEXT_MODEL, max_tokens=4000,
                                                  reasoning_effort="low", timeout=120),
                          instructions=("You compare a draft with a company's described voice and "
                                        "list only paragraphs that clearly don't sound like it "
                                        "(generic, chatty, marketing, wrong self-reference). Be "
                                        "strict about what you list: most drafts have zero or one. "
                                        "Reply with ONLY JSON: {\"off_voice\": [\"…\"]}")),
            f"{voice_section}\n\nDRAFT:\n{draft[:30000]}\n\nReturn the JSON.", VoiceCheck,
            label="Voice check", max_attempts=1)
        words = _tokens(draft)
        return [f'Doesn\'t sound like your company yet: "{q.strip()[:120]}…"'
                for q in got.off_voice if q.strip() and _quoted(q, words)][:5]
    except Exception:  # noqa: BLE001
        logger.warning("Voice check didn't run")
        return []
