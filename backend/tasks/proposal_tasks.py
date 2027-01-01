"""Write the bid package: one background task per document, so one failure can't lose the rest."""
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime, timezone

from app.settings import settings
from app.worker import celery_app
from client.crm_store import get_crm_store
from client.requirements_store import get_requirements_store

logger = logging.getLogger(__name__)

QUEUED, WRITING, WRITTEN, FAILED = "queued", "writing", "written", "failed"

# Progress notes and the "still working" stamp: written to the database off the writer's thread.
_side_writes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="writer-notes")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def writable(row: dict) -> list[dict]:
    return [i for i in row.get("items") or [] if i.get("production", "write") == "write"]


def _filename(title: str, ext: str = ".docx") -> str:
    # Accents become their plain letter (Résumés -> Resumes) before anything unsafe is dropped.
    import unicodedata

    plain = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode()
    clean = re.sub(r"[^A-Za-z0-9 ._()-]+", " ", plain)
    return (" ".join(clean.split())[:80] or "document") + ext


# "All files shall be titled, '<Company Name> CIT Network Services SSN'": the name the government
# files submissions under. The company-name slot comes in many spellings.
_NAME_SLOT = r"[<\[{(]?\s*(?:company|offeror|vendor|contractor|firm|business)(?:'s)?\s+name\s*[>\]})]?"
_TITLE_RULE = re.compile(r"\b(?:titled|named|file\s?names?)\b[^\"“”'‘’]{0,40}[\"“'‘]([^\"”’]*"
                         + _NAME_SLOT + r"[^\"”’]*)[\"”’]", re.I)


def title_rule(row: dict) -> str | None:
    """The file title the solicitation prescribes, with its company-name slot, if it sets one."""
    m = _TITLE_RULE.search((row.get("submission") or {}).get("file_rules") or "")
    return re.sub(r"\.(?:pdf|docx?|xlsx?)$", "", m.group(1).strip(), flags=re.I) if m else None


def required_name(row: dict, item: dict, company: str | None) -> str | None:
    """That title with the company's legal name in it, or None. Several documents to write each
    get their own title after it, so none replaces another."""
    rule = title_rule(row)
    if not rule or not company:
        return None
    name = re.sub(_NAME_SLOT, lambda _: company, rule, count=1, flags=re.I)
    if len(writable(row)) > 1:
        name = f"{name} - {item.get('title')}"
    return _filename(name)


def free_name(row: dict, item_id: str, name: str) -> str:
    """SharePoint replaces a same-named file, so two checklist lines must never share a name."""
    used = {f["title"] for i in row.get("items") or [] if i["id"] != item_id
            for f in i.get("files") or []}
    base, ext = os.path.splitext(name)
    candidate, n = name, 2
    while candidate in used:
        candidate, n = f"{base} ({n}){ext}", n + 1
    return candidate


_VALIDITY = re.compile(r"(?:valid|acceptance period)[^.]{0,60}?\b(\d{2,3})\s*(?:calendar\s*)?days", re.I)


def _cover_meta(opp: dict, row: dict, card: dict, employee_email: str | None, source: str,
                item: dict) -> dict:
    """What the cover, header and footer say. The contact is whoever writes or approved the bid;
    the validity period only when the solicitation sets one."""
    from utils.organizations import user_display_name

    email = employee_email or next((e for e in [row.get("approved_by")] if e and "@" in e), None)
    poc = None
    if email:
        name = user_display_name(email)
        poc = " | ".join(x for x in (name, "[NEEDS: phone]", email) if x)
    m = _VALIDITY.search(source or "")
    return {
        "company": card, "bid_title": opp.get("title"), "agency": opp.get("agency"),
        "volume": item.get("title"), "kind": item.get("kind"),
        "vehicle": opp.get("contract_vehicle"), "poc": poc,
        "rfi": row.get("solicitation_type") == "rfi",
        "validity": f"This proposal is valid for {m.group(1)} calendar days from submission." if m else None,
    }


def queue_package(opportunity_id: str, organization_id: str, employee_email: str | None = None,
                  only_unwritten: bool = True) -> int:
    """Queue every document Collecct can write. Returns how many."""
    store = get_requirements_store()
    row = store.get(organization_id, opportunity_id) or {}
    ids = []
    for item in writable(row):
        if only_unwritten and item.get("gen_status") == WRITTEN:
            continue
        if not item.get("due_now", True):
            continue  # a later round's draft is written with the whole package, from its plan
        ids.append(item["id"])
    # Marked queued in one update, then started: one by one it was two database round trips
    # per document while the person waited on the click.
    store.edit_items(organization_id, opportunity_id, ids,
                     {"gen_status": QUEUED, "gen_error": None, "gen_at": _now()})
    for item_id in ids:
        write_item_task.delay(opportunity_id, organization_id, item_id, employee_email)
    return len(ids)


def queue_item(opportunity_id: str, organization_id: str, item_id: str,
               employee_email: str | None = None) -> None:
    get_requirements_store().edit_item(organization_id, opportunity_id, item_id,
                                       {"gen_status": QUEUED, "gen_error": None, "gen_at": _now()})
    write_item_task.delay(opportunity_id, organization_id, item_id, employee_email)


@celery_app.task(bind=True, name="proposal.write_item", max_retries=1, default_retry_delay=20)
def write_item_task(self, opportunity_id: str, organization_id: str, item_id: str,
                    employee_email: str | None = None) -> dict:
    from agent.company_profile import company_card
    from agent.proposal_grounding import ground
    from agent.proposal_writer import (_page_budget, document_text, notes_text, unverified_numbers,
                                       write_document, writer_session_id)
    from utils import bid_files
    from utils.docx_writer import estimate_pages, front_matter, render
    from utils.fit_pass import fit_document
    from utils.rewrite_pass import rewrite_document
    from agent.standards_reviewer import review_standards
    from agent.voice_profile import check_voice

    store, crm = get_requirements_store(), get_crm_store()
    row = store.get(organization_id, opportunity_id)
    item = next((i for i in (row or {}).get("items") or [] if i["id"] == item_id), None)
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if item is None or opp is None:
        return {"item_id": item_id, "skipped": "not found"}

    # `gen_at` is the heartbeat the checklist reads to tell a slow write from a dead one
    # (requirements_store.expire_stuck): stamped as each long stage starts.
    # Best effort, and at most once every 20 seconds. It runs inside the writer's tool calls,
    # so a database that is slow or drops the connection must never fail a step or hold it up:
    # on a slow-database day every step waited on this write, a document took half an hour, and
    # the model's five-minute cache expired between steps, so each one paid full price again.
    _last_beat = [0.0]

    def beat() -> None:
        if time.time() - _last_beat[0] < 20:
            return
        _last_beat[0] = time.time()

        def stamp() -> None:
            try:
                store.edit_item(organization_id, opportunity_id, item_id, {"gen_at": _now()})
            except Exception:  # noqa: BLE001
                logger.warning("Proposal: couldn't stamp progress for %s", item_id)

        _side_writes.submit(stamp)

    store.edit_item(organization_id, opportunity_id, item_id, {"gen_status": WRITING, "gen_at": _now()})
    say = _narrator(organization_id, opportunity_id, item_id)
    try:
        bid_files.bid_folder(organization_id, opportunity_id)  # before spending a model call
        if settings.WRITER_ENGINE == "skill":
            return _write_skill(organization_id, opportunity_id, item_id, employee_email,
                                store, crm, row, item, opp, say, beat)
        source = store.source_text(organization_id, opportunity_id)
        # A rewrite picks up from this document's last draft (the writer's own session) and the
        # problems found in it; what the person told the writer counts as a source.
        rewrite = any(f.get("generated") for f in item.get("files") or [])
        approx = len(source) // 3000
        say("step", "Read the solicitation" + (f" (about {approx} pages of text)" if approx >= 2 else ""))
        if rewrite:
            told = len(item.get("writer_notes") or [])
            say("step", "Starting from my last draft, the problems found in it"
                        + (f" and the {told} thing{'s' if told != 1 else ''} you've told me" if told else ""))
        say("step", f"Writing “{item.get('title')}”" + (f" (page limit: {item.get('page_limit')})"
                                                       if item.get("page_limit") else ""))
        current = _current_text(organization_id, item) if rewrite else ""
        # Write in the company's own voice, learned from proposals it wrote (agent/voice_profile.py).
        voice, learned_from = _voice_for(organization_id, item)
        if learned_from:
            say("step", f"Writing in your company's voice (learned from {learned_from} of its own documents)")
        doc = write_document(organization_id, opp, row, item, source, employee_email,
                             session_id=writer_session_id(opportunity_id, item_id), rewrite=rewrite,
                             current_text=current, voice=voice,
                             on_search=lambda kind, q, n: say("step", _search_line(kind, q, n)))
        if doc.choices:
            say("thinking", "\n".join(f"• {c}" for c in doc.choices))
        beat()
        card = company_card(organization_id)
        notes = notes_text(item.get("writer_notes"))
        # Facts from the library, claims checked against their own files, notes flagged.
        own = len(doc.gaps)
        gaps = list(doc.gaps) + ground(doc, organization_id, employee_email, source,
                                       card["name"] or "", notes)
        flagged = len(gaps) - own
        say("step", "Checked every claim about your company against its source file"
                    + (f": {flagged} to look at" if flagged else ": all backed"))
        # Over the page limit, the government can stop reading: shorten the prose to fit (never
        # the tables or code-filled facts), before the reword pass so the final wording is its.
        limit, _ = _page_budget(item.get("page_limit"))
        if limit:
            cover, _ = front_matter(item.get("page_limit"), (row.get("format_rules") or {}).get("page_counting"))
            meta = _cover_meta(opp, row, card, employee_email, source, item)
            measure = lambda: estimate_pages(render(doc, opp.get("solicitation_number"),  # noqa: E731
                                                    row.get("format_rules"), meta, item.get("page_limit")),
                                             skip_cover=cover)
            before = measure()
            if before > limit:
                say("step", f"About {before} pages against a {limit}-page limit: shortening it to fit")
                after = fit_document(doc, measure, limit, voice)
                say("step", f"Now about {after} pages" + ("" if after <= limit else ": still over, see the list"))
        beat()
        # The writer's prose, reworded by a model that adds no watermark. After grounding (the
        # markers are gone, the facts are in) and before the number check, which so also covers
        # the new wording.
        beat()
        # Back on since 2026-12-28 with Mistral 5 Flash (settings.REWRITE_MODEL). It was off from
        # 2026-12-10 because Gemma, a much weaker writer than Sonnet, flattened the draft's prose
        # ("basic writing", Parth). Hidden characters and metadata are stripped separately, at
        # every outbound gate (utils/scrub.py).
        gaps += rewrite_document(doc, voice)
        say("step", "Reworded the text so it reads like your team wrote it")
        if voice:
            off = check_voice(doc, voice)
            gaps += off
            say("step", "Checked it sounds like your company" + (f": {len(off)} paragraph(s) to look at" if off else ": it does"))
        beat()
        gaps += _identity_check(document_text(doc), card)
        unverified = unverified_numbers(doc, organization_id, f"{source}\n{notes}")
        if unverified:
            gaps.append("Check these figures and numbers, which aren't in your documents: " + ", ".join(unverified))
            say("step", f"Found {len(unverified)} number{'s' if len(unverified) != 1 else ''} that aren't in your documents")
        # Last, over the final wording AND the facts copied in from the library: is everything it
        # names the current industry standard? An agent with web search judges; code applies only
        # what it can prove is there, never rewrites a fact, and never lets this cost the draft.
        beat()
        found, n = review_standards(doc, source, item.get("title") or doc.title,
                                    on_search=lambda q: say("step", _search_line("web", q, None)))
        gaps = found + gaps  # first: they're what a reviewer most easily misses
        changed = n.get("replaced", 0) + n.get("removed", 0)
        say("step", "Checked every framework, standard and tool against current industry practice"
                    + (": the check didn't run" if n.get("failed") else
                       f": {changed} updated, {n.get('flagged', 0)} for you to check" if found else ": all current"))
        content = render(doc, opp.get("solicitation_number"), row.get("format_rules"),
                         _cover_meta(opp, row, card, employee_email, source, item), item.get("page_limit"))

        # Only a SAM.gov legal name goes in a prescribed title: without a UEI the card's name is
        # the Collecct org name, which the government must never see as the company.
        legal = card.get("name") if card.get("uei") else None
        prescribed = required_name(row, item, legal)
        if title_rule(row) and not prescribed:
            gaps.append(f'Rename the file to the solicitation\'s required title: "{title_rule(row)}". '
                        "Add your UEI in Organisation settings and Collecct will name it for you.")
        name = free_name(row, item_id, prescribed or _filename(item.get("title") or doc.title))
        saved = bid_files.save(organization_id, opportunity_id, name, content,
                               bid_files.subfolder_for(item.get("title")))
        # One current draft per item. What a person attached stays alongside it.
        files = item.get("files") or []
        kept = [f for f in files if not f.get("generated")]
        previous = next((f["id"] for f in files if f.get("generated")), None)
        doc_id = bid_files.record(opportunity_id, "proposal_writer", "proposal", name, saved, previous)
        words = len(document_text(doc).split())
        limit, _ = _page_budget(item.get("page_limit"))
        # Measured on the file itself (tables and headings take room words don't show); the cover
        # is left out only where the solicitation says it doesn't count.
        cover, _ = front_matter(item.get("page_limit"), (row.get("format_rules") or {}).get("page_counting"))
        pages = estimate_pages(content, skip_cover=cover)
        if limit and pages > limit:
            gaps.append(f"About {pages} pages against a {limit}-page limit — needs trimming.")
        # The chat's last messages go in BEFORE the line flips to written: the browser stops
        # polling the moment it sees `written`, so anything posted after that was never shown.
        say("step", f"Saved “{name}” to the bid's folder")
        say("ai", _summary(name, pages, limit, gaps, rewrite))
        store.edit_item(organization_id, opportunity_id, item_id, {
            "files": [*kept, {"id": doc_id, "title": name, "size": len(content), "generated": True,
                              "edit_url": saved["edit_url"]}],
            "gen_status": WRITTEN, "gen_error": None, "gaps": gaps, "pages": pages,
        })
        logger.info("Proposal: wrote %s (%d words, %d gap(s))", name, words, len(gaps))
        return {"item_id": item_id, "status": WRITTEN, "gaps": len(gaps)}
    except bid_files.NoSharePoint as exc:  # a retry can't fix this; a person has to
        # Our own sentence (it says what to connect), so it's safe to show.
        say("ai", f"I can't save documents yet: {exc}")
        store.edit_item(organization_id, opportunity_id, item_id,
                        {"gen_status": FAILED, "gen_error": str(exc)})
        return {"item_id": item_id, "status": FAILED}
    except Exception as exc:  # noqa: BLE001
        from utils.ai_errors import OUT_OF_CREDITS, out_of_credits

        if out_of_credits(exc):  # a retry can't fix this either; a person has to add credits
            logger.warning("Proposal: out of AI credits writing %s", item.get("title"))
            say("ai", OUT_OF_CREDITS)
            store.edit_item(organization_id, opportunity_id, item_id,
                            {"gen_status": FAILED, "gen_error": OUT_OF_CREDITS})
            return {"item_id": item_id, "status": FAILED}
        from utils.ai_errors import CREDIT_TIED_UP, credit_tied_up

        tied_up = credit_tied_up(exc)  # credit held by other documents being written: it frees up
        if self.request.retries < self.max_retries:
            say("step", "The AI account is busy with other documents, so I'm waiting a minute and trying again"
                if tied_up else "That attempt didn't work, so I'm trying again")
            raise self.retry(exc=exc, countdown=60) if tied_up else self.retry(exc=exc)
        # Plain text only: gen_error and the chat are shown in the browser. The raw error is logged.
        logger.exception("Proposal: couldn't write %s", item.get("title"))
        say("ai", CREDIT_TIED_UP if tied_up else
            "I couldn't finish this draft. Ask me to try again, and tell me anything that might help.")
        store.edit_item(organization_id, opportunity_id, item_id,
                        {"gen_status": FAILED,
                         "gen_error": CREDIT_TIED_UP if tied_up else "Couldn't write this document. Try again."})
        return {"item_id": item_id, "status": FAILED}


# ---- the chat beside each document ----------------------------------------------------------

def _narrator(organization_id: str, opportunity_id: str, item_id: str):
    """`say(role, text)` for this document's chat. Never raises: the chat is a window onto the
    work, and a failed write to it must not cost the document."""
    from client.writer_thread_store import get_writer_thread_store

    thread = get_writer_thread_store()

    def post(role: str, text: str) -> None:
        try:
            thread.add(organization_id, opportunity_id, item_id, role, text)
        except Exception:  # noqa: BLE001
            logger.warning("Writer chat: couldn't post a %s message for %s", role, item_id)

    def say(role: str, text: str) -> None:
        # Off the writer's own thread: these lines are posted from inside its tool calls, and a
        # slow database must not hold a step up (see `beat`). One worker, so they stay in order.
        _side_writes.submit(post, role, text)

    return say


_SEARCHED = {
    "past_performance": ("your past performance", "contract", "contracts"),
    "resumes": ("your team's resumes", "person", "people"),
    "library": ("your documents", "passage", "passages"),
}


def _skill_line(kind: str, what: str, found: int | None) -> str:
    """The chat line for one step of the skill writer (agent/document_writer.py)."""
    w = " ".join((what or "").split())[:120]
    if kind == "read":
        return f"Read “{w}” from your documents"
    if kind == "view":
        return "Checked the layout of my draft" if w.startswith("own draft") else f"Looked at the layout of “{w}”"
    if kind == "build":
        pages = w.replace("pages=", "")
        return f"Built the document ({pages} pages)" if pages and pages != "None" else "Built the document"
    if kind == "bid":
        if w.startswith("form fields "):
            return f"Read the fields of the government's form “{w.removeprefix('form fields ')}”"
        if w.startswith("fill form "):
            return f"Filled in the government's own form “{w.removeprefix('fill form ')}”"
        return "Checked the solicitation's files for a form to fill in" if w == "list files" else \
            f"Opened the solicitation's “{w.removeprefix('open ')}”"
    if kind == "subcontractor":
        return f"Looked up your subcontractor {w}" + (f": {found} file{'s' if found != 1 else ''} to read" if found else "")
    if kind == "subcontractor_file":
        return f"Read “{w}” from your subcontractor's files"
    if kind == "images":
        return f"Took your logo and pictures from “{w}”"
    return _search_line(kind, what, found)


def _as_list(value) -> list[str]:  # noqa: ANN001
    """A summary field as a list of lines: the writer sometimes answers one text, not a list
    (a string iterated as a list printed "• F • i • l • l…" and hid every gap)."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [ln.strip(" -•*\t") for ln in re.split(r"\n+|;\s+(?=[A-Z])", value) if ln.strip(" -•*\t")]
    return []


def _write_skill(organization_id: str, opportunity_id: str, item_id: str, employee_email: str | None,
                 store, crm, row: dict, item: dict, opp: dict, say, beat) -> dict:
    """The Write button on the skill writer: research, write, lay out and self-check in one agent
    run (agent/document_writer.py), then save to the bid's folder like every other draft."""
    import io

    from docx import Document

    from agent.company_profile import company_card
    from agent.document_writer import write_with_skill
    from agent.proposal_writer import _page_budget
    from utils import bid_files
    from utils.docx_writer import estimate_pages, front_matter
    from utils.scrub import clean_file

    source = store.source_text(organization_id, opportunity_id)
    rewrite = any(f.get("generated") for f in item.get("files") or [])
    approx = len(source) // 3000
    say("step", "Read the solicitation" + (f" (about {approx} pages of text)" if approx >= 2 else ""))
    brief = dict(item)
    if rewrite:
        current = _current_text(organization_id, item)
        told = len(item.get("writer_notes") or [])
        say("step", "Starting from my last draft"
                    + (f" and the {told} thing{'s' if told != 1 else ''} you've told me" if told else ""))
        if current:
            brief["detail"] = (item.get("detail") or "") + (
                "\n\nYOUR LAST DRAFT of this document (keep what works, fix what the reviewer told you, "
                f"then rebuild the whole file):\n{current[:20000]}")
    say("step", f"Writing “{item.get('title')}”" + (f" (page limit: {item.get('page_limit')})"
                                                   if item.get("page_limit") else ""))
    voice, learned_from = _voice_for(organization_id, item)
    if learned_from:
        say("step", f"Writing in your company's voice (learned from {learned_from} of its own documents)")

    def on_step(kind: str, what: str, found: int | None) -> None:
        beat()  # every tool call is progress: keeps a 10-minute write from looking stuck
        say("step", _skill_line(kind, what, found))

    # A bid with a package (agent/bid_package.py) has one plan every document follows, and
    # each document belongs to a round with its own rules.
    from client.package_store import get_package_store

    pkg = get_package_store().get(organization_id, opportunity_id, full=True) or {}
    bid = pkg.get("bid") or {}
    phase = next((p for p in bid.get("phases") or [] if p.get("name") == item.get("phase")), None)
    output = "output.pptx" if item.get("output") == "slides" else "output.docx"
    siblings = [i.get("title") for i in row.get("items") or []
                if phase and i.get("phase") == item.get("phase") and i.get("id") != item_id
                and not i.get("dropped_by_reread")]
    from client.llm_client import cost_meter
    from utils.team import bid_team_text

    team = bid_team_text(organization_id, opportunity_id) if phase else ""
    with cost_meter() as spent:
        res = write_with_skill(organization_id, {**opp, "id": opportunity_id}, bid if phase else row, brief, source,
                               employee_email, voice=voice, on_search=on_step,
                               plan=((pkg.get("plan_text") or "") + team) if phase else "", phase=phase,
                               siblings=siblings, output=output)
    # What this document cost to write, kept on its line (the exact charge, see client/llm_client.py).
    store.edit_item(organization_id, opportunity_id, item_id, {"gen_cost": spent.usage})
    logger.info("Proposal: writing %s cost $%.2f in %d model calls", item.get("title"), spent.usage["cost"], spent.usage["calls"])
    if not res.get("docx"):
        raise RuntimeError("The writer finished without saving a document.")
    summary = res.get("summary") or {}
    if _as_list(summary.get("choices")):
        say("thinking", "\n".join(f"• {c}" for c in _as_list(summary.get("choices"))))
    beat()
    card = company_card(organization_id)
    gaps = [*_as_list(summary.get("gaps")), *_as_list(summary.get("to_verify"))]
    if res.get("forms"):  # the government's own PDF forms, one file each
        return _save_forms(organization_id, opportunity_id, item_id, row, item, res["forms"], gaps, rewrite, say)
    ext = Path(res.get("output") or output).suffix  # ".pdf" when the government's own form was handed back
    if ext == ".docx":  # a deck has no Word paragraphs to check the address in
        text = "\n".join(p.text for p in Document(io.BytesIO(res["docx"])).paragraphs)
        gaps += _identity_check(text, card)

    legal = card.get("name") if card.get("uei") else None
    prescribed = required_name(row, item, legal)
    if title_rule(row) and not prescribed:
        gaps.append(f'Rename the file to the solicitation\'s required title: "{title_rule(row)}". '
                    "Add your UEI in Organisation settings and Collecct will name it for you.")
    name = free_name(row, item_id, prescribed or _filename(item.get("title") or "Document", ext))
    content = clean_file(name, res["docx"])
    saved = bid_files.save(organization_id, opportunity_id, name, content,
                           bid_files.subfolder_for(item.get("title")))
    files = item.get("files") or []
    kept = [f for f in files if not f.get("generated")]
    previous = next((f["id"] for f in files if f.get("generated")), None)
    doc_id = bid_files.record(opportunity_id, "proposal_writer", "proposal", name, saved, previous)
    limit, _ = _page_budget(item.get("page_limit"))
    cover, _ = front_matter(item.get("page_limit"), (row.get("format_rules") or {}).get("page_counting"))
    pages = summary.get("pages") if isinstance(summary.get("pages"), int) or ext != ".docx" \
        else estimate_pages(content, skip_cover=cover)
    pages = pages if isinstance(pages, int) else 0
    if limit and pages > limit:
        gaps.append(f"About {pages} pages against a {limit}-page limit — needs trimming.")
    say("step", f"Saved “{name}” to the bid's folder")
    # Files the government supplied that the writer filled beside its own document, each under
    # its own name. They follow the written file, which stays the line's first (previewed) one.
    beside = []
    was = {f.get("title"): f for f in files if f.get("generated")}
    for own_name, data in res.get("also") or []:
        their = free_name(row, item_id, own_name)
        if their == name:
            continue
        theirs = clean_file(their, data)
        put = bid_files.save(organization_id, opportunity_id, their, theirs, bid_files.subfolder_for(item.get("title")))
        beside.append({"id": bid_files.record(opportunity_id, "proposal_writer", "proposal", their, put,
                                              (was.get(their) or {}).get("id")),
                       "title": their, "size": len(theirs), "generated": True, "edit_url": put["edit_url"]})
        say("step", f"Saved the government's file “{their}” to the bid's folder")
    say("ai", _summary(name, pages, limit, gaps, rewrite))
    store.edit_item(organization_id, opportunity_id, item_id, {
        "files": [*kept, {"id": doc_id, "title": name, "size": len(content), "generated": True,
                          "edit_url": saved["edit_url"]}, *beside],
        "gen_status": WRITTEN, "gen_error": None, "gaps": gaps, "pages": pages,
    })
    logger.info("Proposal (skill writer): wrote %s (%d gap(s))", name, len(gaps))
    return {"item_id": item_id, "status": WRITTEN, "gaps": len(gaps)}


def _save_forms(organization_id: str, opportunity_id: str, item_id: str, row: dict, item: dict,
                forms: list[tuple[str, bytes]], gaps: list[str], rewrite: bool, say) -> dict:
    """Save the government's own PDF forms as this line's files: ONE FILE PER FORM, each under
    the name it came with from SAM.gov, exactly as it came except for the blocks typed in. Two
    amendments are two files. They are never merged into one and never renamed (2027-01-01: the
    writer had stitched two SF 30s into a single PDF and renamed their fields to do it)."""
    from utils import bid_files, pdf_forms
    from utils.scrub import clean_file

    store = get_requirements_store()
    files = item.get("files") or []
    kept = [f for f in files if not f.get("generated")]
    before = {f.get("title"): f for f in files if f.get("generated")}
    made, pages = [], 0
    for own_name, data in forms:
        name = free_name(row, item_id, own_name)  # another line's file of the same name is never replaced
        content = clean_file(name, data)
        saved = bid_files.save(organization_id, opportunity_id, name, content,
                               bid_files.subfolder_for(item.get("title")))
        doc_id = bid_files.record(opportunity_id, "proposal_writer", "proposal", name, saved,
                                  (before.get(name) or {}).get("id"))
        made.append({"id": doc_id, "title": name, "size": len(content), "generated": True,
                     "edit_url": saved["edit_url"]})
        pages += pdf_forms.page_count(content) if name.lower().endswith(".pdf") else 0
        say("step", f"Saved the government's form “{name}” to the bid's folder")
    # Collecct never deletes from the bid's folder, so an earlier copy of this line stays there.
    left = [t for t in before if t not in {m["title"] for m in made}]
    if left:
        gaps.append("These are now the government's own forms. Earlier copies are still in the bid's folder: "
                    + ", ".join(f'"{t}"' for t in left) + ". Delete them there so they are not sent by mistake.")
    names = "”, “".join(m["title"] for m in made)  # _summary puts the outer quotes on
    say("ai", _summary(names, pages, None, gaps, rewrite))
    store.edit_item(organization_id, opportunity_id, item_id, {
        "files": [*kept, *made], "gen_status": WRITTEN, "gen_error": None, "gaps": gaps, "pages": pages})
    logger.info("Proposal (skill writer): kept %d government form(s) for %s (%d gap(s))",
                len(made), item.get("title"), len(gaps))
    return {"item_id": item_id, "status": WRITTEN, "gaps": len(gaps), "forms": len(made)}


def _search_line(kind: str, query: str, found: int | None) -> str:
    q = " ".join((query or "").split())[:80]
    if kind == "helper":  # the writer started a sub-agent (agent/writer_helpers.py)
        task = " ".join((query or "").split())
        return f"Started helper {found}: {task[:140] + ('…' if len(task) > 140 else '')}"
    if "@" in kind:  # a helper's own search
        base, who = kind.split("@", 1)
        return f"Helper {who}: " + _search_line(base, query, found)[0].lower() + _search_line(base, query, found)[1:]
    if kind == "web" or found is None:
        return f"Searched the web for “{q}”"
    where, one, many = _SEARCHED.get(kind, ("your library", "result", "results"))
    return (f"Searched {where} for “{q}”: "
            + (f"{found} {one if found == 1 else many}" if found else "nothing matched"))


def _summary(name: str, pages: int, limit: int | None, gaps: list[str], rewrite: bool) -> str:
    """What the writer says when a draft is done: where it is, how long, what needs a person."""
    head = (f"{'Rewritten' if rewrite else 'Done'}: “{name}”, about {pages} page{'s' if pages != 1 else ''}"
            + (f" of {limit} allowed." if limit else "."))
    asks = [g.replace("Ask the contracting officer: ", "") for g in gaps if g.startswith("Ask the contracting officer:")]
    needs = [g for g in gaps if not g.startswith("Ask the contracting officer:")]
    parts = [head]
    if needs:
        parts.append("Needs a look before it goes out:\n" + "\n".join(f"• {g}" for g in needs[:6])
                     + (f"\n…and {len(needs) - 6} more in the list." if len(needs) > 6 else ""))
    if asks:
        parts.append("Worth asking the contracting officer:\n" + "\n".join(f"• {a}" for a in asks[:4]))
    parts.append("Ask me why I wrote anything, or tell me what to change.")
    return "\n\n".join(parts)



ANSWERING = "answering"
EDITING = "editing"


_STREET = re.compile(r"\b\d{2,6}\s+(?:[A-Z0-9][\w.]*\s+){0,4}(?:Route|Rt\.?|Road|Rd\.?|Street|St\.?|Avenue|"
                     r"Ave\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Highway|Hwy\.?|Lane|Ln\.?|Parkway|Pkwy\.?|Way)\b[^.;\n]{0,40}")
_UEI = re.compile(r"\b[A-HJ-NP-Z0-9]{12}\b")
_CAGE = re.compile(r"\bCAGE(?: code)?[:\s]+([A-Z0-9]{5})\b", re.I)


def _identity_check(text: str, card: dict) -> list[str]:
    """The company's own address, UEI and CAGE as the writer typed them, against the company record
    (SAM.gov). Old proposals in the library carry old addresses: a draft on 2026-12-09 printed an
    office Nexagen left years ago. A mismatch is a line for the reviewer; nothing is rewritten."""
    out: list[str] = []
    norm = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())  # noqa: E731
    known = norm(" ".join(card.get("address_lines") or []))
    if known:
        for m in _STREET.finditer(text or ""):
            number = re.match(r"\d+", m.group(0)).group(0)
            if number not in known:
                out.append(f'Address "{m.group(0).strip()}" isn\'t your registered address '
                           f'({", ".join(card.get("address_lines") or [])}). It may come from an old proposal.')
    uei = (card.get("uei") or "").upper()
    if uei:
        for m in set(_UEI.findall(text or "")):
            if m != uei and re.search(r"\d", m) and re.search(r"[A-Z]", m) and f"UEI {m}" in text.replace(":", ""):
                out.append(f"UEI {m} isn't your registered UEI ({uei}).")
    cage = (card.get("cage") or "").upper()
    if cage:
        for m in set(_CAGE.findall(text or "")):
            if m.upper() != cage:
                out.append(f"CAGE code {m} isn't your registered CAGE code ({cage}).")
    return out[:5]


def _voice_for(organization_id: str, item: dict) -> tuple[str, int]:
    """The voice section for the writer, and how many documents it was learned from. ("", 0) when
    the company has none yet; never raises, so a write never waits on it failing."""
    from agent.voice_profile import writer_block

    try:
        return writer_block(organization_id, f"{item.get('title') or ''} {item.get('detail') or ''}",
                            item.get("kind"))
    except Exception:  # noqa: BLE001
        logger.exception("Voice: couldn't build the writer's voice section")
        return "", 0


def _current_file(organization_id: str, item: dict) -> tuple[dict, bytes] | None:
    """(document row, bytes) of this item's drafted file as it is in storage now, or None."""
    from utils import bid_files

    f = next((x for x in item.get("files") or [] if x.get("generated")), None)
    doc = get_crm_store().get_document(f["id"]) if f else None
    if not doc or not doc.get("sharepoint_item_id"):
        return None
    return doc, bid_files.read(organization_id, doc)


def _current_text(organization_id: str, item: dict) -> str:
    """The drafted file's text as people left it (for a rewrite or an answer). "" if unreadable:
    the writer then falls back on its own last draft."""
    from utils.doc_blocks import plain_text

    try:
        got = _current_file(organization_id, item)
        return plain_text(got[1]) if got else ""
    except Exception:  # noqa: BLE001
        logger.warning("Couldn't read the current file for %s", item.get("id"))
        return ""



@celery_app.task(bind=True, name="proposal.answer", max_retries=1, default_retry_delay=10)
def answer_task(self, opportunity_id: str, organization_id: str, item_id: str, question: str,
                employee_email: str | None = None) -> dict:
    """Answer a question in a document's chat. Never touches the document."""
    from agent.proposal_writer import answer_question, last_draft, writer_session_id
    from client.writer_thread_store import get_writer_thread_store

    store = get_requirements_store()
    row = store.get(organization_id, opportunity_id) or {}
    item = next((i for i in row.get("items") or [] if i["id"] == item_id), None)
    if item is None:
        return {"item_id": item_id, "skipped": "not found"}
    say = _narrator(organization_id, opportunity_id, item_id)
    say("step", f"Re-reading my draft of “{item.get('title')}” and our conversation")
    try:
        answer = answer_question(
            organization_id, item,
            _current_text(organization_id, item) or last_draft(writer_session_id(opportunity_id, item_id)),
            get_writer_thread_store().recent_conversation(organization_id, opportunity_id, item_id),
            question, employee_email,
            on_search=lambda kind, q, n: say("step", _search_line(kind, q, n)),
        )
        say("ai", answer)
        return {"item_id": item_id, "answered": True}
    except Exception as exc:  # noqa: BLE001
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        logger.exception("Writer chat: couldn't answer on %s", item_id)
        from utils.ai_errors import OUT_OF_CREDITS, out_of_credits

        from utils.ai_errors import credit_sentence

        say("ai", credit_sentence(exc) or "Sorry, I couldn't answer that just now. Please ask again.")
        return {"item_id": item_id, "answered": False}
    finally:
        store.edit_item(organization_id, opportunity_id, item_id, {"chat_status": None})


@celery_app.task(bind=True, name="proposal.edit_paragraph", max_retries=0)
def edit_paragraph_task(self, opportunity_id: str, organization_id: str, item_id: str, block_id: str,
                        seen_text: str, instruction: str, employee_email: str | None = None) -> dict:
    """Rewrite one paragraph the person picked, in the file as it stands, through the same checks
    as a full draft. Nothing else in the file changes. If the paragraph or the file changed while
    we worked, nothing is saved and the person is told."""
    from agent.company_profile import company_card
    from agent.paragraph_editor import rewrite_paragraph
    from agent.proposal_grounding import ground
    from agent.proposal_writer import Section, WrittenDocument, notes_text, unverified_numbers
    from agent.standards_reviewer import review_standards
    from utils import bid_files, file_store
    from utils.doc_blocks import BlockChanged, neighbours, replace_paragraph
    from utils.docx_writer import estimate_pages, front_matter
    from utils.office_props import clean
    from utils.rewrite_pass import rewrite_document

    store = get_requirements_store()
    row = store.get(organization_id, opportunity_id) or {}
    item = next((i for i in row.get("items") or [] if i["id"] == item_id), None)
    if item is None:
        return {"item_id": item_id, "skipped": "not found"}
    say = _narrator(organization_id, opportunity_id, item_id)
    beat = lambda: store.edit_item(organization_id, opportunity_id, item_id, {"chat_at": _now()})  # noqa: E731
    try:
        got = _current_file(organization_id, item)
        if not got:
            say("ai", "I can't find this document's file in the bid folder, so I can't change it. "
                      "Write the document again first.")
            return {"item_id": item_id, "status": "no file"}
        record, content = got
        before_version = file_store.describe(organization_id, record["drive_id"], record["sharepoint_item_id"])
        try:
            heading, before, after = neighbours(content, block_id, seen_text)
        except BlockChanged as exc:
            say("ai", str(exc))
            return {"item_id": item_id, "status": "changed"}
        say("step", "Read the paragraph and the ones around it" + (f" in “{heading}”" if heading else ""))
        source = store.source_text(organization_id, opportunity_id)
        voice, _ = _voice_for(organization_id, item)
        edit = rewrite_paragraph(organization_id, item, seen_text, instruction, heading, before, after,
                                 source, employee_email, voice=voice,
                                 on_search=lambda kind, q, n: say("step", _search_line(kind, q, n)))
        beat()
        # The same gates as a full draft, on a one-paragraph document.
        mini = WrittenDocument(title=item.get("title") or "", sections=[Section(paragraphs=[edit.paragraph])])
        card = company_card(organization_id)
        # The paragraph as it stood was checked when it was written: the editor may cite it
        # ([[notes|…]]) for the facts it keeps, and restating it isn't an unsourced claim.
        notes = (notes_text(item.get("writer_notes")) +
                 f"\nTHE PARAGRAPH BEFORE THIS EDIT:\n{seen_text}").strip()
        gaps = ground(mini, organization_id, employee_email, source, card["name"] or "", notes)
        say("step", "Checked the new paragraph's company facts against their source files"
                    + (f": {len(gaps)} to look at" if gaps else ": all backed"))
        beat()
        gaps += rewrite_document(mini, voice)
        gaps += _identity_check(mini.sections[0].paragraphs[0] if mini.sections[0].paragraphs else "", card)
        unverified = unverified_numbers(mini, organization_id, f"{source}\n{notes}")
        if unverified:
            gaps.append("Check these figures and numbers, which aren't in your documents: " + ", ".join(unverified))
        beat()
        found, n = review_standards(mini, source, item.get("title") or "",
                                    on_search=lambda q: say("step", _search_line("web", q, None)))
        gaps = found + gaps
        say("step", "Checked it against current industry standards"
                    + (": the check didn't run" if n.get("failed") else f": {len(found)} to look at" if found else ": all current"))
        new_text = mini.sections[0].paragraphs[0] if mini.sections[0].paragraphs else edit.paragraph

        # Save only onto the file we read: if anyone saved it meanwhile, their work wins.
        now = file_store.describe(organization_id, record["drive_id"], record["sharepoint_item_id"])
        if now.get("version") != before_version.get("version"):
            say("ai", "Someone saved this file while I was working, so I didn't change it (that would "
                      "overwrite their edit). Refresh the preview and ask me again.")
            return {"item_id": item_id, "status": "file moved"}
        name = now.get("name") or record.get("title")
        if name != record.get("title"):
            say("ai", f"The file was renamed to “{name}” in the folder, so I didn't save over it. "
                      "Rename it back, or write the document again.")
            return {"item_id": item_id, "status": "renamed"}
        updated = clean(replace_paragraph(content, block_id, seen_text, new_text), card.get("name") or "")
        try:
            saved = bid_files.save(organization_id, opportunity_id, name, updated,
                                   bid_files.subfolder_for(item.get("title")))
        except bid_files.NoSharePoint as exc:
            say("ai", f"I couldn't save the change: {exc} If the file is open in Word, close it and ask again.")
            return {"item_id": item_id, "status": "save failed"}
        bid_files.record(opportunity_id, "proposal_writer", "proposal", name, saved, record.get("id") or record.get("_id"))
        cover, _ = front_matter(item.get("page_limit"), (row.get("format_rules") or {}).get("page_counting"))
        pages = estimate_pages(updated, skip_cover=cover)
        kept = [g for g in item.get("gaps") or [] if g not in gaps]
        store.edit_item(organization_id, opportunity_id, item_id, {"gaps": gaps + kept, "pages": pages})
        say("step", f"Saved the change to “{name}”")
        msg = f"Changed that paragraph. {edit.note.strip()}"
        if gaps:
            msg += "\n\nNeeds a look:\n" + "\n".join(f"• {g}" for g in gaps[:5])
        say("ai", msg)
        logger.info("Paragraph edit on %s/%s: %d gap(s)", opportunity_id, item_id, len(gaps))
        return {"item_id": item_id, "status": "edited", "gaps": len(gaps)}
    except Exception:  # noqa: BLE001
        logger.exception("Paragraph edit failed on %s", item_id)
        say("ai", "I couldn't change that paragraph just now, and the file is as it was. Please try again.")
        return {"item_id": item_id, "status": "failed"}
    finally:
        store.edit_item(organization_id, opportunity_id, item_id, {"chat_status": None})
