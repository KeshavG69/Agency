"""Build the whole bid package for one opportunity, in the app.

The documents become checklist items (so the preview, the chat and paragraph edits work on every
one), saved in the bid's folder like any draft. The package row keeps the rounds, the plan, and
the review people act on: the scorecard and what only the company can supply.
"""
from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.worker import celery_app
from client.crm_store import get_crm_store
from client.package_store import READY, get_package_store
from client.requirements_store import get_requirements_store

logger = logging.getLogger(__name__)

# Documents written at once. Writers mostly wait on the model, so six is light; the heavy step
# (LibreOffice) has its own gate of two in agent/document_writer.py.
_WRITERS = 6


# ---- what a build may keep from the last one ------------------------------------------------
# Reading the rounds, settling the plan and writing a document are model calls: run twice they
# give different words, so a second build would rewrite (and re-bill) every document and undo
# people's edits. A build therefore keeps whatever its inputs have not changed, and
# "rebuild everything" (fresh) is how a plan is refreshed after the library changes.

def _hash(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


_ITEM_FIELDS = ("title", "detail", "page_limit", "format", "phase", "output", "production")


def item_mark(item: dict, plan_hash: str) -> str:
    """What a document was written from: the plan and the item's own instructions."""
    return _hash(plan_hash, [item.get(k) for k in _ITEM_FIELDS])


def plan_kept(prev: dict, source_hash: str, fresh: bool) -> bool:
    """The stored rounds and plan still stand: same solicitation text, and no rebuild asked."""
    return bool(not fresh and prev.get("source_hash") == source_hash and prev.get("bid") and prev.get("plan"))


def to_write(items: list[dict], written: dict, plan_hash: str, fresh: bool, done: str = "written") -> list[str]:
    """Ids of the documents this build must write: never written, failed, or written from a
    different plan or different instructions. One written from this plan is left alone, edits
    people made to it since included."""
    return [i["id"] for i in items
            if fresh or i.get("gen_status") != done or written.get(i["id"]) != item_mark(i, plan_hash)
            or not any(f.get("generated") for f in i.get("files") or [])]


_BEAT_SECONDS = 20
# Part of every grade's mark. Raise it when the grader's rules change, so a bid graded under the
# old rules is graded again at its next build instead of keeping a score the rules no longer give.
GRADER_RULES = "2027-01-01f a blank is not an answer; whole documents read; limits with exclusions"


def keep_alive(organization_id: str, opportunity_id: str, plan: bool = False) -> str:
    """Stamp the package row every few seconds for as long as this run is the one building it.
    The thread dies with the worker, which is the point: a stamp that stops is a dead build.
    It ends by itself when the run finishes, fails or is replaced."""
    import threading

    pkg = get_package_store()
    run = pkg.start_beat(organization_id, opportunity_id, plan)

    def loop() -> None:
        while True:
            time.sleep(_BEAT_SECONDS)
            try:
                if not pkg.beat(organization_id, opportunity_id, run, plan):
                    return
            except Exception:  # noqa: BLE001 — a dropped database call must not end the beat
                logger.debug("Package heartbeat missed for %s", opportunity_id)

    threading.Thread(target=loop, daemon=True, name=f"beat-{opportunity_id[-6:]}").start()
    return run


def _market_text(organization_id: str, opportunity_id: str) -> str:
    """The bid's market intelligence for the planner, if it is ready. Never waited for and never
    a reason to fail: a plan settled without it is the plan every bid had before."""
    try:
        from agent.market_agent import for_planner
        from client.market_store import get_market_store

        return for_planner(get_market_store().get(organization_id, opportunity_id))
    except Exception:  # noqa: BLE001
        logger.exception("Couldn't read the market intelligence for %s", opportunity_id)
        return ""


def settle_plan(organization_id: str, opportunity_id: str, opp: dict, source: str,
                employee_email: str | None, prev: dict, fresh: bool, stage, timings: dict):
    """The rounds as read and the one plan every document is written from: the stored ones when
    they still stand, else read and settled now and saved. Returns (bid, plan, proof, kept).

    The build and the Solution tab's "Build the solution" both come through here, so a plan
    settled early is saved exactly as a build would save it and the build that follows keeps it
    instead of paying for a second one."""
    from agent.master_plan import MasterPlan, build_master_plan, plan_text
    from agent.phase_plan import read_phases

    pkg = get_package_store()
    source_hash = _hash(source)
    if plan_kept(prev, source_hash, fresh):
        stage("Using the plan already settled for this bid")
        return prev["bid"], MasterPlan(**prev["plan"]), {"dropped": prev.get("plan_dropped") or []}, True

    stage("Reading every round of the solicitation")
    t = time.time()
    bid = read_phases(opp.get("title") or "this solicitation", source).model_dump()
    timings["read_the_rounds"] = round(time.time() - t)

    stage("Settling one plan for the whole bid")
    t = time.time()
    from utils.team import bid_team_text

    plan, proof = build_master_plan(organization_id, {**opp, "id": opportunity_id}, bid, source, employee_email,
                                    team=bid_team_text(organization_id, opportunity_id),
                                    market=_market_text(organization_id, opportunity_id))
    timings["master_plan"] = round(time.time() - t)
    pkg.set(organization_id, opportunity_id, {
        "bid": bid, "plan": plan.model_dump(), "plan_text": plan_text(plan),
        "plan_dropped": proof["dropped"], "source_hash": source_hash, "written_from": {},
        # A new plan is nobody's edit yet.
        "plan_edited_at": None, "plan_edited_by": None, "plan_built_at": datetime.now(timezone.utc)})
    return bid, plan, proof, False


def sync_checklist(organization_id: str, opportunity_id: str, bid: dict) -> tuple[dict, int]:
    """Make the checklist hold the documents the rounds ask for, and return (the row, how many
    of its first lines Collecct writes). Called as soon as the plan is settled AND again by the
    build: the list used to change only when the build began, so the count on screen went 11,
    then 17, while a person was already working from it (2027-01-01)."""
    from agent.bid_package import _jobs, company_lines

    jobs, _ = _jobs(bid)
    wanted = []
    for j in jobs:
        item, phase = j["item"], j["phase"]
        detail = item.get("detail") or ""
        if j["draft_only"]:
            # These words are part of each form line's mark (item_mark): changing them makes every
            # existing bid rewrite its forms at the next build, over any edits people made. The rule
            # for a form the government supplies as a PDF is given to the writer at run time instead
            # (agent/document_writer.write_with_skill).
            detail += ("\n\nThis is a government form only the company can answer and sign. Reproduce the form "
                       "faithfully, fill in the company's identifying details from the plan, and leave every "
                       "answer, attestation, date and signature as a blank. Never tick a box or state an answer.")
        wanted.append({"title": item["title"], "kind": item.get("kind", "other"),
                       "production": item.get("production", "write"), "detail": detail,
                       "page_limit": item.get("page_limit"), "format": item.get("format"),
                       "source_ref": item.get("source_ref"), "phase": phase.get("name"),
                       "phase_order": phase.get("order"), "due_now": bool(phase.get("due_now")),
                       "output": item.get("output"), "needs_restricted": bool(item.get("needs_restricted"))})
    row = get_requirements_store().sync_package(organization_id, opportunity_id, wanted, company_lines(bid)) or {}
    return row, len(wanted)


@celery_app.task(bind=True, name="package.plan", max_retries=0)
def plan_package_task(self, opportunity_id: str, organization_id: str,
                      employee_email: str | None = None, fresh: bool = False) -> dict:
    """Settle the bid's solution on its own, before any document is written (the Solution tab)."""
    from utils.ai_errors import credit_sentence

    pkg, req, crm = get_package_store(), get_requirements_store(), get_crm_store()
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if opp is None:
        pkg.plan_done(organization_id, opportunity_id, "This bid could not be found.")
        return {"opportunity_id": opportunity_id, "skipped": "not found"}
    try:
        keep_alive(organization_id, opportunity_id, plan=True)
        source = req.source_text(organization_id, opportunity_id)
        if not source.strip():
            pkg.plan_done(organization_id, opportunity_id,
                          "Open the Requirements tab first, so Collecct can read the solicitation.")
            return {"opportunity_id": opportunity_id, "status": "failed"}
        prev = pkg.get(organization_id, opportunity_id, full=True) or {}
        timings: dict[str, int] = {}
        bid, *_ = settle_plan(organization_id, opportunity_id, opp, source, employee_email, prev, fresh,
                              lambda text: pkg.plan_stage(organization_id, opportunity_id, text), timings)
        sync_checklist(organization_id, opportunity_id, bid)
        pkg.plan_done(organization_id, opportunity_id)
        return {"opportunity_id": opportunity_id, "status": "ready", **timings}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Solution plan failed for %s", opportunity_id)
        # Plain text only: this message is shown in the browser. The raw error is logged above.
        pkg.plan_done(organization_id, opportunity_id,
                      credit_sentence(exc) or "Couldn't build the solution this time. Try again in a few minutes.")
        return {"opportunity_id": opportunity_id, "status": "failed"}


def queue_build(opportunity_id: str, organization_id: str, employee_email: str | None = None,
                fresh: bool = False) -> None:
    get_package_store().mark_building(organization_id, opportunity_id, "Queued")
    build_package_task.delay(opportunity_id, organization_id, employee_email, fresh)


@celery_app.task(bind=True, name="package.build", max_retries=0)
def build_package_task(self, opportunity_id: str, organization_id: str,
                       employee_email: str | None = None, fresh: bool = False) -> dict:
    from agent.bid_package import _jobs
    from agent.master_plan import plan_text, proven_facts
    from agent.proposal_grader import check_consistency, grade_phase, library_texts
    from app.settings import settings
    from tasks.proposal_tasks import FAILED, QUEUED, WRITTEN, _current_file, _now, write_item_task
    from utils import bid_files
    from utils.ai_errors import CREDIT_TIED_UP, OUT_OF_CREDITS, credit_sentence, credit_tied_up

    pkg, req, crm = get_package_store(), get_requirements_store(), get_crm_store()
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if opp is None:
        return {"opportunity_id": opportunity_id, "skipped": "not found"}
    stage = lambda text: pkg.stage(organization_id, opportunity_id, text)  # noqa: E731
    timings: dict[str, int] = {}
    t0 = time.time()
    try:
        run = keep_alive(organization_id, opportunity_id)
        source = req.source_text(organization_id, opportunity_id)
        if not source.strip():
            pkg.mark_failed(organization_id, opportunity_id,
                            "Open the Requirements tab first, so Collecct can read the solicitation.")
            return {"opportunity_id": opportunity_id, "status": "failed"}
        try:
            bid_files.bid_folder(organization_id, opportunity_id)  # before spending a model call
        except bid_files.NoSharePoint as exc:  # our own sentence: it says what to connect
            pkg.mark_failed(organization_id, opportunity_id, str(exc))
            return {"opportunity_id": opportunity_id, "status": "failed"}

        prev = pkg.get(organization_id, opportunity_id, full=True) or {}
        bid, plan, proof, kept = settle_plan(organization_id, opportunity_id, opp, source, employee_email,
                                             prev, fresh, stage, timings)
        if not kept:
            prev = {}
        # The bid's subcontractors are read after the plan wherever it is read. None gives "",
        # so a bid without them is written from the same mark as before.
        from utils.team import bid_team_text

        team = bid_team_text(organization_id, opportunity_id)
        plan_hash = _hash(plan_text(plan) + team)

        jobs, theirs = _jobs(bid)
        row, count = sync_checklist(organization_id, opportunity_id, bid)
        # sync_package lists the package's documents first, in the order asked for. By position,
        # not by title: a line that was already on the checklist keeps its own title, so a lookup
        # by the plan's title silently left that document out of the build.
        # The price is part of the package: with PriceIQ connected it is priced now, alongside
        # the writing, from the files the reader of the rounds named. Nobody clicks anything.
        from tasks.pricing_tasks import price_with_build

        price_with_build(organization_id, opportunity_id, employee_email)
        mine = [i["id"] for i in (row.get("items") or [])[:count]]
        by_id = {i["id"]: i for i in row.get("items") or []}
        written_from = dict(prev.get("written_from") or {})
        todo = to_write([by_id[i] for i in mine], written_from, plan_hash, fresh, WRITTEN)

        kept = len(mine) - len(todo)
        stage(f"Writing {len(todo)} documents from the plan" + (f" ({kept} unchanged, kept)" if kept else ""))
        t = time.time()
        req.edit_items(organization_id, opportunity_id, todo,
                       {"gen_status": QUEUED, "gen_error": None, "gen_at": _now()})

        held: list[str] = []  # refused only because the other writers were holding the credit

        def write(item_id: str, alone: bool = False) -> None:
            # Run here, not through the queue, so the task's own retry never happens: a failed
            # attempt is tried once more, and a document that still has no file is marked failed.
            # Left at "writing", the build would call itself ready with a document missing.
            #
            # A request refused because the other writers hold the credit (six at once reserve
            # more than a low balance) is NOT retried on a timer: the long documents hold that
            # credit for longer than any sensible wait, and five timed retries still lost a
            # one-page form (2026-12-24). It is put aside and written after the others are done
            # (alone=True), when nothing holds credit and only an empty account can refuse it.
            now, tied_up = None, False
            # A build declared dead (its stamps stopped for five minutes) may only have been
            # stalled. If someone has since pressed "Try again", that build owns the bid now: this
            # one must not write a second copy beside it.
            if not pkg.owns(organization_id, opportunity_id, run):
                logger.warning("Package: build %s no longer owns %s, not writing %s", run, opportunity_id, item_id)
                return
            for attempt in range(1, (3 if alone else 2) + 1):
                tied_up = False
                try:
                    write_item_task.run(opportunity_id, organization_id, item_id, employee_email)
                except Exception as exc:  # noqa: BLE001 — the package goes on
                    tied_up = credit_tied_up(exc)
                    logger.warning("Package: writing %s failed (attempt %d): %s", item_id, attempt,
                                   "credit held by work in progress" if tied_up else type(exc).__name__)
                    if not tied_up:
                        logger.exception("Package: writing %s failed", item_id)
                now = next((i for i in (req.get(organization_id, opportunity_id) or {}).get("items") or []
                            if i.get("id") == item_id), None)
                if now and now.get("gen_status") == WRITTEN:
                    # Marked as each one finishes, so a build that dies at 8 of 12 keeps those 8.
                    written_from[item_id] = item_mark(now, plan_hash)
                    pkg.set(organization_id, opportunity_id, {f"written_from.{item_id}": written_from[item_id]})
                    return
                if now and now.get("gen_error") == OUT_OF_CREDITS:  # another try can't fix this
                    return
                if tied_up and not alone:
                    held.append(item_id)
                    req.edit_item(organization_id, opportunity_id, item_id,
                                  {"gen_status": QUEUED, "gen_error": None, "gen_at": _now()})
                    return
                if tied_up:
                    time.sleep(30)  # a request that just ended can take a moment to release its hold
            if tied_up:
                req.edit_item(organization_id, opportunity_id, item_id,
                              {"gen_status": FAILED, "gen_error": CREDIT_TIED_UP})
            elif not (now and now.get("gen_status") == FAILED):
                req.edit_item(organization_id, opportunity_id, item_id,
                              {"gen_status": FAILED, "gen_error": "Couldn't write this document. Try again."})

        with ThreadPoolExecutor(max_workers=_WRITERS) as pool:
            list(pool.map(write, todo))
        if held:
            stage(f"Writing {len(held)} {'document' if len(held) == 1 else 'documents'} that had to wait for credit")
            for item_id in held:  # one at a time: nothing else is holding credit now
                write(item_id, alone=True)
        timings["write_all_documents"] = round(time.time() - t)
        row = req.get(organization_id, opportunity_id) or {}

        stage("Checking the documents against each other and grading them")
        t = time.time()
        # Every document of the package is reviewed, not only the ones this build wrote: the
        # scorecard is of the whole bid. A round whose files are byte for byte what was last
        # reviewed (by the same reviewer, against the same plan) keeps that review.
        tmp = Path(tempfile.mkdtemp(prefix="package_"))
        files: dict[str, tuple[Path, dict]] = {}
        marks: dict[str, str] = {}
        for item in row.get("items") or []:
            if item.get("id") not in mine:
                continue
            try:
                got = _current_file(organization_id, item)
            except Exception:  # noqa: BLE001
                got = None
            if got:
                path = tmp / (got[0].get("title") or f"{item['id']}.docx")
                path.write_bytes(got[1])
                files[item["id"]] = (path, item)
                marks[item["id"]] = hashlib.sha1(got[1]).hexdigest()
        reviewed = prev.get("reviewed") or {}
        old_grades = {g.get("phase"): g for g in prev.get("grades") or []}
        proven, library = proven_facts(plan), None
        grades, now_reviewed = [], {}
        for phase in bid["phases"]:
            docs = [(k, p, i) for k, (p, i) in files.items() if i.get("phase") == phase.get("name")
                    and i.get("production", "write") == "write" and "Question and Answer Preparation" not in i["title"]]
            if not docs:
                continue
            name, key = phase.get("name"), f"round_{phase.get('order')}"  # the name is a model's words
            mark = _hash(settings.GRADER_MODEL, GRADER_RULES, plan_hash, sorted(marks[k] for k, _, _ in docs))
            if reviewed.get(key) == mark and name in old_grades:
                grades.append(old_grades[name])
                now_reviewed[key] = mark
                continue
            try:
                if library is None:
                    library = library_texts(organization_id, employee_email)
                graded = {k for k, _, _ in docs}
                beside = [(p.name, i.get("title") or "") for k, (p, i) in files.items()
                          if k not in graded and i.get("phase") == phase.get("name")]
                grades.append(grade_phase([p for _, p, _ in docs], [i for _, _, i in docs], phase, bid,
                                          proven, library, beside=beside))
                now_reviewed[key] = mark
            except Exception:  # noqa: BLE001
                logger.exception("Package: couldn't grade %s", name)
        all_mark = _hash(settings.GRADER_MODEL, GRADER_RULES, plan_hash, sorted(marks.values()))
        if reviewed.get("all") == all_mark and prev.get("clashes") is not None:
            clashes = prev["clashes"]
            now_reviewed["all"] = all_mark
        else:
            try:
                clashes = check_consistency([p for p, _ in files.values()], plan_text(plan) + team)
                now_reviewed["all"] = all_mark
            except Exception:  # noqa: BLE001
                logger.exception("Package: consistency check failed")
                clashes = None
        timings["grade_and_cross_check"] = round(time.time() - t)
        timings["total"] = round(time.time() - t0)

        restricted = (opp.get("restricted_documents") or {}).get("documents") or []
        pkg.set(organization_id, opportunity_id, {
            "status": READY, "stage": None, "error": None, "grades": grades, "clashes": clashes,
            "timings_seconds": timings, "built_at": datetime.now(timezone.utc),
            "written": len(files), "planned": len(mine), "rewritten": len(todo), "reviewed": now_reviewed,
            # Named, so "ready" never hides a document the build could not write.
            "not_written": [by_id[i].get("title") for i in mine if i not in files and i in by_id],
            "needs_input": {"decisions": plan.decisions, "company_supplies": theirs, "restricted": restricted,
                            "eligibility": bid.get("eligibility") or [], "ai_rules": bid.get("ai_rules") or "",
                            "unproven_left_out": proof["dropped"]},
        })
        return {"opportunity_id": opportunity_id, "status": "ready", "written": len(files), **timings}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Package build failed for %s", opportunity_id)
        # Plain text only: this message is shown in the browser. The raw error is logged above.
        pkg.mark_failed(organization_id, opportunity_id,
                        credit_sentence(exc) or "Couldn't build the package this time. Try again in a few minutes.")
        return {"opportunity_id": opportunity_id, "status": "failed"}
