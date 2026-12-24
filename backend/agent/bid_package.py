"""The whole bid in one go: every round's documents, written from one plan, checked and zipped.

    read the rounds  ->  settle the master plan  ->  write every document from it
                     ->  check they agree  ->  grade each round  ->  one zip

What only the company can supply (a price, a signature, an attestation, a document it holds, a
file the government withholds) is never written here: it is listed in `Needs your input`.
Rounds that are not due yet are prepared as drafts and kept in their own folders, so nothing
meant for later is submitted by mistake.

This module only writes files under `out`. Storing a package on an opportunity is the caller's job.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.settings import settings

logger = logging.getLogger(__name__)


def _slug(text: str, limit: int = 60) -> str:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", plain).strip("_")[:limit] or "document"


def _lines(value) -> list[str]:  # noqa: ANN001
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [value.strip()] if isinstance(value, str) and value.strip() else []


def _to_pdf(path: Path) -> Path | None:
    try:
        from agent.document_writer import _to_pdf as gated  # one gate for every LibreOffice run

        gated(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(path.parent), str(path)],
              capture_output=True, timeout=180)
        pdf = path.with_suffix(".pdf")
        return pdf if pdf.exists() else None
    except Exception:  # noqa: BLE001
        return None


def company_lines(bid: dict) -> list[dict]:
    """What the company prices or attaches itself, in every round, as checklist lines. They are not
    written by Collecct, but they belong on the list: a price line is where "Price with PriceIQ"
    lives, and a round whose price is due later had no line at all, so the button never showed."""
    out = []
    for phase in bid.get("phases") or []:
        for item in phase.get("items") or []:
            if item.get("production") in ("price", "provide") and item.get("title"):
                out.append({"title": item["title"], "kind": item.get("kind", "other"),
                            "production": item["production"], "detail": item.get("detail") or "",
                            "page_limit": item.get("page_limit"), "format": item.get("format"),
                            "source_ref": item.get("source_ref"), "phase": phase.get("name"),
                            "phase_order": phase.get("order"), "due_now": bool(phase.get("due_now")),
                            "output": item.get("output"), "needs_restricted": bool(item.get("needs_restricted"))})
    return out


def _jobs(bid: dict) -> tuple[list[dict], list[str]]:
    """(what we write, what only the company can supply), from the rounds as read."""
    jobs, theirs = [], []
    for phase in bid.get("phases") or []:
        n = 0
        for item in phase.get("items") or []:
            kind, out = item.get("production", "write"), item.get("output", "document")
            where = f"{phase.get('name')}: {item.get('title')}"
            if kind == "price":
                theirs.append(f"PRICE - {where}. Collecct does not set prices; this comes from the company (PriceIQ later).")
            elif kind == "provide":
                theirs.append(f"PROVIDE - {where}. An existing company document to attach.")
            elif out == "email":
                theirs.append(f"SEND - {where}. {item.get('detail') or ''}")
            elif kind == "sign" and out != "form":
                theirs.append(f"SIGN OR ATTEST - {where}. {item.get('detail') or ''}")
            else:
                n += 1
                draft_only = kind == "sign"
                if draft_only:
                    theirs.append(f"COMPLETE AND SIGN - {where}. A draft of the form is in the package; "
                                  "only the company can answer and sign it.")
                jobs.append({"phase": phase, "item": item, "n": n, "draft_only": draft_only,
                             "output": "output.pptx" if out == "slides" else "output.docx"})
                if out == "slides":  # a pitch is presented, then questioned: prepare for the questions too
                    n += 1
                    jobs.append({"phase": phase, "n": n, "draft_only": False, "output": "output.docx", "item": {
                        "title": f"{item.get('title')} - Question and Answer Preparation", "kind": "other",
                        "production": "write", "output": "document",
                        "detail": ("Preparation for the government's questions after the presentation. For each area "
                                   "the solicitation says will be evaluated and each line an evaluator checks, the "
                                   "hardest questions the government is likely to ask (scenario-based where the "
                                   "solicitation says so), each with: the answer in 4-6 sentences drawn from the "
                                   "master plan, which ROLE on the team should answer, and what not to say. Open "
                                   "with a one-page list of the ten most likely questions. Internal preparation "
                                   "material, not for submission."),
                        "needs_restricted": False}})
    return jobs, theirs


def _same(a: str, b: str) -> bool:
    """Whether a review's name for a document means this file or title."""
    na, nb = (re.sub(r"[^a-z0-9]+", " ", Path(x or "").stem.lower()).strip() for x in (a, b))
    na, nb = re.sub(r"^\d+ ", "", na), re.sub(r"^\d+ ", "", nb)
    return bool(na) and bool(nb) and (na in nb or nb in na)


def _fix_notes(results: list[dict], grades: list[dict], clashes: list | None) -> dict[int, list[str]]:
    """{index in results: what the review says that document must correct}. Only what could get
    the offer rejected (banned content, attestations, promises for others) and contradictions:
    thin answers and blanks are for people, in the scorecard."""
    def which(name: str) -> int | None:
        for n, r in enumerate(results):
            if r.get("ok") and (_same(name, r.get("file") or "") or _same(name, r.get("title") or "")):
                return n
        return None

    notes: dict[int, list[str]] = {}
    say = {"banned_content": "This round does not allow this content. Remove it",
           "attested_as_fact": "Only the company can attest this. Replace it with a highlighted fill-in",
           "promise_for_others": "This commits someone else. Make the company the doer and the other "
                                 "party's part a request or an assumption stated as one"}
    for g in grades:
        for f in g["judgement"]["flags"]:
            n = which(f["document"])
            if n is not None and f["kind"] in say:
                notes.setdefault(n, []).append(f'{say[f["kind"]]}: "{f["quote"]}" ({f["why"]})')
    for c in clashes or []:
        plan_side = [x for x in ("first", "second") if c[x].strip().lower() == "master plan"]
        for side in ("first", "second"):
            n = which(c[side])
            if n is None:
                continue
            other = "second" if side == "first" else "first"
            if plan_side or results[n]["order"] > 1 or which(c[other]) is None:
                # the plan wins; between two documents the later round's draft follows the earlier
                notes.setdefault(n, []).append(
                    f'This contradicts {c[other]} on "{c["what"]}". You wrote: "{c[side + "_quote"]}". '
                    f'It says: "{c[other + "_quote"]}". Follow the master plan; if the plan is silent, match the other.')
    return notes


def build_package(organization_id: str, opp: dict, source_text: str, out: Path, *,
                  employee_email: str | None = None, restricted: list[str] | None = None,
                  workers: int = 6, correct: bool = False, resume: bool = False, log=print) -> dict:
    """Build the whole package under `out`. Returns the manifest (also saved as manifest.json).

    `organization_id` is the organisation whose library the company's facts come from.
    `restricted` are documents the notice withholds (agent/restricted_docs.py), named for the
    company's to-do list."""
    from agent.document_writer import write_with_skill
    from agent.master_plan import build_master_plan, plan_text
    from agent.phase_plan import read_phases
    from agent.proposal_grader import check_consistency, grade_phase
    from tasks.proposal_tasks import _voice_for

    out = Path(out)
    work = out / "_work"
    work.mkdir(parents=True, exist_ok=True)
    timings: dict[str, int] = {}
    t0 = time.time()

    from client.llm_client import cost_meter

    costs: dict = {"documents": []}
    # `resume`: a build that was cut off keeps what it had already paid for (the rounds, the
    # plan, every finished document) and writes only the rest.
    kept = resume and (work / "phases.json").exists() and (work / "master_plan.json").exists()
    if kept and (work / "costs.json").exists():
        costs = json.loads((work / "costs.json").read_text())
        costs["documents"] = [d for d in costs.get("documents") or [] if d.get("ok")]
    t = time.time()
    if kept:
        bid = json.loads((work / "phases.json").read_text())
    else:
        with cost_meter() as spent:
            bid_model = read_phases(opp.get("title") or "this solicitation", source_text)
        costs["read_the_rounds"] = spent.usage
        bid = bid_model.model_dump()
    (work / "phases.json").write_text(json.dumps(bid, indent=1, default=str))
    timings["read_the_rounds"] = round(time.time() - t)
    log(f"ROUNDS {timings['read_the_rounds']}s: {len(bid['phases'])} round(s), "
        f"{sum(len(p['items']) for p in bid['phases'])} item(s), {len(bid['scored_points'])} scored line(s)")

    t = time.time()
    if kept:
        from agent.master_plan import MasterPlan

        plan = MasterPlan(**json.loads((work / "master_plan.json").read_text()))
        dropped = work / "plan_dropped.json"
        proof = {"dropped": json.loads(dropped.read_text()) if dropped.exists() else []}
        log("RESUMED: keeping the rounds and the plan from the build that was cut off")
    else:
        with cost_meter() as spent:
            plan, proof = build_master_plan(organization_id, opp, bid, source_text, employee_email,
                                            on_search=lambda k, q, h: log(f"  plan: {k} {str(q)[:80]}"))
        costs["master_plan"] = spent.usage
        (work / "plan_dropped.json").write_text(json.dumps(proof["dropped"], default=str))
        log(f"COST so far: reading the rounds ${costs['read_the_rounds']['cost']:.2f}, the plan ${spent.usage['cost']:.2f}")
    plan_str = plan_text(plan)
    (work / "master_plan.json").write_text(json.dumps(plan.model_dump(), indent=1, default=str))
    (work / "master_plan.txt").write_text(plan_str)
    timings["master_plan"] = round(time.time() - t)
    log(f"PLAN {timings['master_plan']}s: {len(plan.innovations)} innovation(s), {len(plan.targets)} target(s), "
        f"{len(plan.references)} reference(s), {len(proof['dropped'])} unproven item(s) dropped")

    jobs, theirs = _jobs(bid)
    disclosure = ""
    if bid.get("ai_rules"):
        disclosure = (f"For any AI-use disclosure this solicitation requires: this draft was written with Collecct "
                      f"using the model {settings.WRITER_MODEL} (scope: research, drafting and layout of all "
                      "sections), from the public solicitation files and the company's own documents only. No human "
                      "expert has reviewed it yet, so any certification of human review stays a fill-in.")

    def folder(phase: dict) -> Path:
        tag = "Submit_Now" if phase.get("due_now") else "Prepared_For_Later"
        d = out / f"Phase_{phase.get('order')}_{tag}_{_slug(phase.get('name'), 40)}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def run(job: dict, fix: dict | None = None) -> dict:
        """Write one document. `fix` = {"notes": [...], "last": text of the draft to correct}."""
        phase, item = job["phase"], dict(job["item"])
        siblings = [j["item"]["title"] for j in jobs if j["phase"] is phase and j is not job]
        if disclosure:
            item["writer_notes"] = [{"text": disclosure}]
        if fix:
            item["writer_notes"] = [*(item.get("writer_notes") or []), *[{"text": n} for n in fix["notes"]]]
            item["detail"] = (item.get("detail") or "") + (
                "\n\nYOUR LAST DRAFT of this document was reviewed. Keep its structure, content and layout; "
                "correct ONLY what the reviewer's notes name, then rebuild the whole file.\n" + fix["last"][:70000])
        if job["draft_only"]:
            item["detail"] = (item.get("detail") or "") + (
                "\n\nThis is a government form only the company can answer and sign. Reproduce the form faithfully "
                "from the solicitation, fill in the company's identifying details from the plan, and leave every "
                "answer, attestation, date and signature as a blank for the company. Never tick a box or state an answer.")
        ext = Path(job["output"]).suffix
        name = f"{job['n']:02d}_{'DRAFT_TO_SIGN_' if job['draft_only'] else ''}{_slug(item['title'])}{ext}"
        if resume and not fix and (folder(phase) / name).exists():  # finished before the build was cut off
            log(f"KEPT [{phase.get('name')}] {item['title']}")
            return {"ok": True, "file": str((folder(phase) / name).relative_to(out)), "summary": {},
                    "phase": phase.get("name"), "order": phase.get("order"), "title": item["title"], "seconds": 0,
                    "draft_only": job["draft_only"], "needs_restricted": bool(item.get("needs_restricted")),
                    "item": job["item"], "job": job}
        started = time.time()
        meter = cost_meter()
        meter.__enter__()  # closed below, so a document that fails still shows what it cost
        try:
            voice, _ = _voice_for(organization_id, item)
            res = write_with_skill(organization_id, opp, bid, item, source_text, employee_email, voice=voice,
                                   workdir=work / f"p{phase.get('order')}_{job['n']:02d}{'_fix' if fix else ''}",
                                   plan=plan_str,
                                   phase=phase, siblings=siblings, output=job["output"])
            if not res.get("docx"):
                raise RuntimeError("the writer saved no file")
            path = folder(phase) / name
            path.write_bytes(res["docx"])
            if phase.get("due_now") and ext == ".docx":
                _to_pdf(path)
            done = {"ok": True, "file": str(path.relative_to(out)), "summary": res.get("summary") or {}}
        except Exception as exc:  # noqa: BLE001 — one document failing must not lose the package
            logger.exception("Package: couldn't write %s", item.get("title"))
            from utils.ai_errors import out_of_credits

            done = {"ok": False, "error": "out of AI credits" if out_of_credits(exc) else "the writer failed"}
        meter.__exit__()
        secs = round(time.time() - started)
        use = meter.usage
        costs["documents"].append({"title": item["title"], "phase": phase.get("name"), "fix": bool(fix),
                                   "ok": done["ok"], "seconds": secs, **use})
        (work / "costs.json").write_text(json.dumps(costs, indent=1, default=str))  # kept if the run is stopped
        log(f"COST ${use['cost']:.2f} [{item['title']}] {use['calls']} calls, input {use['input']:,} "
            f"({round(100 * use['cache_read'] / use['input']) if use['input'] else 0}% from cache), output {use['output']:,}")
        log(f"{'FIXED' if fix else 'WROTE'} {secs}s [{phase.get('name')}] {item['title']}: "
            f"{'ok' if done['ok'] else done['error']}")
        return {**done, "phase": phase.get("name"), "order": phase.get("order"), "title": item["title"],
                "seconds": secs, "draft_only": job["draft_only"], "needs_restricted": bool(item.get("needs_restricted")),
                "item": job["item"], "job": job}

    t = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run, jobs))
    timings["write_all_documents"] = round(time.time() - t)

    from agent.master_plan import proven_facts
    from agent.proposal_grader import read_file

    proven = proven_facts(plan)
    try:
        from agent.proposal_grader import library_texts
        library = library_texts(organization_id, employee_email)
    except Exception:  # noqa: BLE001 — the review still runs; it just can't clear a claim against the files
        library = None

    def review(only: set[int] | None = None, before: list[dict] | None = None) -> tuple[list[dict], list | None]:
        """Grade each round (only the rounds in `only`, keeping `before` for the rest) and
        cross-check every document. Rounds are graded at the same time."""
        written = [r for r in results if r["ok"]]
        todo = []
        for phase in bid["phases"]:
            mine = [r for r in written if r["order"] == phase.get("order") and not r["draft_only"]
                    and "Question and Answer Preparation" not in r["title"]]
            if mine and (only is None or phase.get("order") in only):
                todo.append((phase, mine))

        def one(pm):  # noqa: ANN001
            phase, mine = pm
            with cost_meter() as spent:
                try:
                    return grade_phase([out / r["file"] for r in mine], [r["item"] for r in mine], phase, bid, proven, library)
                except Exception:  # noqa: BLE001
                    logger.exception("Package: couldn't grade %s", phase.get("name"))
                    return None
                finally:
                    costs.setdefault("review", []).append({"what": phase.get("name"), **spent.usage})

        def cross():
            with cost_meter() as spent:
                try:
                    return check_consistency([out / r["file"] for r in written], plan_str)
                except Exception:  # noqa: BLE001
                    logger.exception("Package: consistency check failed")
                    return None
                finally:
                    costs.setdefault("review", []).append({"what": "documents against each other", **spent.usage})

        with ThreadPoolExecutor(max_workers=len(todo) + 1) as pool:
            cross_f = pool.submit(cross)
            fresh = [g for g in pool.map(one, todo) if g]
        names = {g["phase"] for g in fresh}
        kept = [g for g in (before or []) if g["phase"] not in names]
        order = {p.get("name"): p.get("order") for p in bid["phases"]}
        return sorted([*kept, *fresh], key=lambda g: order.get(g["phase"], 0)), cross_f.result()

    t = time.time()
    grades, clashes = review()
    timings["grade_and_cross_check"] = round(time.time() - t)

    # One correction pass: a document the review found something disqualifying in, or that
    # contradicts another, is rewritten once with exactly those findings, then reviewed again.
    t = time.time()
    # Off for now: it rewrites the flagged documents a second time, which was about a third of a
    # package's cost. The findings still reach the Scorecard for a person to act on.
    notes = _fix_notes(results, grades, clashes) if correct else {}
    revised = []
    if notes:
        log(f"FIXING {len(notes)} document(s) the review flagged")
        targets = [(n, r) for n, r in enumerate(results) if n in notes]

        def redo(pair):  # noqa: ANN001
            n, r = pair
            try:
                last = read_file(out / r["file"])["text"]
            except Exception:  # noqa: BLE001
                return n, None
            new = run(r["job"], {"notes": notes[n], "last": last})
            return n, new if new["ok"] else None

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, new in pool.map(redo, targets):
                if new:  # a failed correction keeps the first draft
                    new["seconds"] += results[n]["seconds"]
                    results[n] = {**new, "revised_for": notes[n]}
                    revised.append(new["title"])
        if revised:
            grades, clashes = review({results[n]["order"] for n in notes}, grades)
    timings["correct_and_review_again"] = round(time.time() - t)
    timings["total"] = round(time.time() - t0)

    manifest = {"bid": opp.get("title"), "solicitation_number": opp.get("solicitation_number"),
                "summary": bid.get("summary"), "timings_seconds": timings, "costs": costs, "documents": [
                    {k: r.get(k) for k in ("phase", "title", "file", "ok", "error", "seconds", "draft_only",
                                           "needs_restricted", "revised_for")} for r in results],
                "grades": grades, "clashes": clashes, "plan_dropped": proof["dropped"],
                "models": {"writer": settings.WRITER_MODEL, "grader": settings.GRADER_MODEL}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))

    # The zip is the documents and nothing else. The scorecard and what the company must supply
    # are screens in Collecct (the Scorecard tab), fed from this manifest: never files.
    manifest["needs_input"] = {"decisions": plan.decisions, "company_supplies": theirs,
                               "restricted": restricted or [], "unproven_left_out": proof["dropped"]}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    archive = out.parent / f"{_slug(opp.get('solicitation_number') or opp.get('title') or 'bid', 40)}_Package.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file() and not ({"_work", "_review"} & set(f.parts)) and f.name != "manifest.json":
                z.write(f, Path(out.name) / f.relative_to(out))
    manifest["zip"] = str(archive)
    log(f"DONE {timings['total']}s -> {archive}")
    return manifest
