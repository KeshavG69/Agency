"""Opportunity actions — the human approval gate + kicking off capture."""
import asyncio
import logging
import os
import tempfile
import uuid
from datetime import date

from celery import group
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from auth.dependencies import get_current_user
from utils.cache import cached
from client.crm_store import MAX_PAGE_SIZE, get_crm_store
from client.idrive_storage import get_idrive_storage
from models.opportunity import Opportunity
from tasks.analyst_tasks import analyze_opportunity_task, run_analyst_batch
from tasks.capture_tasks import capture_task, run_capture_batch
from tasks.crm_tasks import recommend_contacts_task
from tasks.mail_tasks import draft_one_outreach_task, draft_outreach_task

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/opportunities", tags=["opportunities"])


_MAX_MANUAL_FILES = 20


def _upload_one(file_path: str, org: str, opp_id: str, filename: str) -> tuple[str, str]:
    """Blocking iDrive upload of a single file — run in a worker thread."""
    safe = os.path.basename(filename or "document").strip() or "document"
    key_name = f"{uuid.uuid4().hex[:12]}_{safe}"
    return get_idrive_storage().upload_document(
        file_path=file_path, user_id=org, proposal_id=opp_id, filename=key_name
    )


class SamLink(BaseModel):
    url: str


@router.post("/from-sam")
def import_from_sam_link(body: SamLink, current_user: dict = Depends(get_current_user)) -> dict:
    """Add an opportunity by pasting its SAM.gov link: the notice's details now, then its files,
    page text and the Analyst's verdict in the background (it shows under Ingesting meanwhile)."""
    from utils.sam_gov import NotBiddable, notice_id_from_url, public_opportunity

    notice_id = notice_id_from_url(body.url)
    if not notice_id:
        raise HTTPException(status_code=400, detail=(
            "That doesn't look like a SAM.gov opportunity link. Copy the address of the notice's "
            "page, for example https://sam.gov/opp/…/view."))
    try:
        opp = public_opportunity(notice_id)
    except NotBiddable as exc:  # our own sentence: an award, a cancellation… nothing to import
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:  # noqa: BLE001 — the real error is logged in public_opportunity
        raise HTTPException(status_code=502, detail="SAM.gov didn't respond. Try again in a minute.")
    if opp is None:
        raise HTTPException(status_code=404, detail="SAM.gov has no notice at that link.")

    organization_id = str(current_user["organization_id"])
    crm = get_crm_store()
    action, opportunity_id = crm.upsert_opportunity(opp, organization_id)
    # Also when the daily scan found it first: pasting the link is the person choosing it.
    crm.mark_added_by(opportunity_id, organization_id, current_user.get("email") or "")
    crm.set_ingesting(opportunity_id, organization_id, True)
    from tasks.sam_document_tasks import import_from_link

    import_from_link.delay(opportunity_id, organization_id)
    return {"opportunity_id": opportunity_id, "created": action == "created", "title": opp.title,
            "processing": True, "warning": (opp.extra or {}).get("import_warning")}


@router.post("/manual")
async def create_manual_opportunity(
    title: str = Form(...),
    number: str | None = Form(None),
    description: str | None = Form(None),
    agency: str | None = Form(None),
    due_date: str | None = Form(None),          # YYYY-MM-DD — drives the task schedule
    contract_vehicle: str | None = Form(None),  # one of the org's own vehicles (GSA MAS …)
    sin: str | None = Form(None),
    files: list[UploadFile] = File(default=[]),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Manually add an opportunity: title + solicitation number + description + files.

    Creates the opportunity row, uploads each file to iDrive e2 (recording a document
    pointer with its object key), then hands off to a background task that parses the
    files (LiteParse), digests them into document_text (stuff-if-small / map-reduce
    with the small model), and kicks the Analyst. Returns immediately.
    """
    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    if files and len(files) > _MAX_MANUAL_FILES:
        raise HTTPException(status_code=400, detail=f"Too many files (max {_MAX_MANUAL_FILES})")

    due = (due_date or "").strip() or None
    if due:
        try:
            due = date.fromisoformat(due).isoformat()
        except ValueError:
            raise HTTPException(status_code=400, detail="due_date must be YYYY-MM-DD")

    organization_id = str(current_user["organization_id"])
    crm = get_crm_store()

    opp = Opportunity(
        title=title,
        solicitation_number=(number or "").strip() or None,
        description=(description or "").strip() or None,
        agency=(agency or "").strip() or None,
        response_deadline=due,
        contract_vehicle=(contract_vehicle or "").strip() or None,
        sin=(sin or "").strip() or None,
        source="manual",
    )
    try:
        opportunity_id = crm.insert_opportunity(opp, organization_id)
    except DuplicateKeyError:
        # One opportunity per solicitation number in an org. A new file for it is an amendment.
        existing = crm.opps.find_one({"organization_id": organization_id,
                                      "solicitation_number": opp.solicitation_number}, {"title": 1})
        name = f'"{existing["title"]}"' if existing and existing.get("title") else "an opportunity"
        raise HTTPException(status_code=409, detail=(
            f"You already have {name} with solicitation number {opp.solicitation_number}. Open it "
            "and use Add amendment for new files, or enter a different number."))
    crm.mark_added_by(opportunity_id, organization_id, current_user.get("email") or "")
    # Mark it "ingesting" so the UI shows it in the Ingesting section until the
    # background pipeline (parse -> digest -> Analyst verdict) completes. Cleared by
    # apply_verdict on success, or by the tasks below on terminal failure.
    crm.set_ingesting(opportunity_id, organization_id, True)

    # Upload each file to iDrive (shared storage) here so the bytes are durable and
    # reachable by the worker container. The upload is blocking (boto3) -> offload to
    # a thread so it doesn't block the event loop. A per-file failure is skipped, not fatal.
    uploaded = 0
    for f in files:
        data = await f.read()
        if not data:
            continue
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            tmp.write(data)
            tmp.flush()
            try:
                url, key = await asyncio.to_thread(
                    _upload_one, tmp.name, organization_id, opportunity_id, f.filename or "document"
                )
            except Exception as exc:  # noqa: BLE001 — don't fail the whole add on one bad upload
                logger.warning("Manual upload: iDrive upload failed for %s: %s", f.filename, exc)
                continue
        crm.create_document(
            opportunity_id,
            agent_id="manual_upload",
            doc_type="solicitation",
            title=os.path.basename(f.filename or "document"),
            url=url,
            object_key=key,
        )
        uploaded += 1

    # Parse + digest + analyze off the request path. Lazy import: app.worker imports
    # manual_upload_tasks, so a top-level import here re-enters this module mid-load
    # (empty router at include time). Matches the notify_tasks/sharepoint_tasks pattern below.
    from tasks.manual_upload_tasks import process_manual_upload_task

    process_manual_upload_task.delay(opportunity_id, organization_id)

    return {
        "opportunity_id": opportunity_id,
        "created": True,
        "files": uploaded,
        "processing": True,
    }


# REMOVED: GET /api/opportunities — the whole org enriched in one payload (~10 MB / 9.5 s
# on a large org). The pagination migration it was "kept during" is finished: the list
# uses /page (SLIM rows + total + counts, fetched concurrently) and the detail pane loads
# documents/calls/tasks lazily via /{id}. Its frontend caller was already dead code.


def _list_filters(
    status: str | None = Query(None),
    agency: list[str] = Query(default=[]),
    naics: list[str] = Query(default=[]),
    set_aside: list[str] = Query(default=[]),
    source: str | None = Query(None),
    value: str | None = Query(None),
    due: int | None = Query(None),
    q: str | None = Query(None),
    posted_date: str | None = Query(None),
    group: str | None = Query(None),
) -> dict:
    """The shared pipeline filter/search/calendar params, mapped to crm_store kwargs."""
    return {
        "status": status, "agencies": agency, "naics": naics, "set_asides": set_aside,
        "source": source, "value_bucket": value, "due_days": due, "q": q, "posted_date": posted_date,
        "group": group,
    }


def _org_scope(current_user: dict) -> tuple[str, str, bool]:
    return (
        str(current_user["organization_id"]),
        str(current_user["_id"]),
        current_user.get("role") == "admin",
    )


@router.get("/page")
def list_opportunities_page(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    with_counts: bool = Query(True, description="Include the status pill counts in this response"),
    filters: dict = Depends(_list_filters),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """One SLIM, filtered, sorted page of opportunities + the total + the status counts.

    The counts ride along by default so the list costs the browser ONE request instead of
    two: rows, total and pill counts are fetched concurrently in the store (see
    `list_page`), so including them is close to free. `/counts` is still there for the
    poll loop, which wants counts WITHOUT re-fetching a page of rows.
    """
    org, viewer, is_admin = _org_scope(current_user)
    crm = get_crm_store()
    items, total, counts = crm.list_page(
        org, viewer_id=viewer, is_admin=is_admin,
        offset=offset, limit=limit, with_counts=with_counts, **filters,
    )
    body = {"items": items, "total": total, "offset": offset, "limit": limit}
    if counts is not None:
        body["groups"] = counts.pop("groups", None)
        body["counts"] = counts
        body["in_flight"] = counts.get("ingesting", 0) + counts.get("processing", 0)
    return body


@router.get("/counts")
def opportunity_counts(
    filters: dict = Depends(_list_filters),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Per-status pill counts for the current facet/search/date filter + an in-flight total
    (ingesting + processing) used to arm the frontend's background poll.

    Still its own endpoint because the poll wants ONLY the counts — re-fetching a page of
    rows every few seconds to learn a number would be worse than the two calls we just
    merged. For the initial render, prefer `/page?with_counts=true`.
    """
    org, viewer, is_admin = _org_scope(current_user)
    crm = get_crm_store()
    counts = crm.status_counts(org, viewer_id=viewer, is_admin=is_admin, **filters)
    return {"counts": counts, "in_flight": counts.get("ingesting", 0) + counts.get("processing", 0),
            "groups": crm.group_counts(org, viewer_id=viewer, is_admin=is_admin, **filters)}


# The dropdown options are a `distinct()` across the whole org. They were recomputed on
# EVERY page load to fill lists that change when a new agency or NAICS first appears —
# perhaps once a day. Five minutes of staleness is imperceptible here and takes the query
# off the hot path entirely.
_FACETS_TTL_SECONDS = 300


@router.get("/facets")
def opportunity_facets(current_user: dict = Depends(get_current_user)) -> dict:
    """Distinct agency / NAICS / set-aside dropdown options (RBAC-scoped), cached 5 min."""
    org, viewer, is_admin = _org_scope(current_user)
    # The cache key MUST carry the org AND the viewer's scope: an admin sees every
    # opportunity's facets, a member only their own, so one key per (org, scope) or a
    # member would be served the admin's wider list.
    key = f"facets:opps:{org}:{'admin' if is_admin else viewer}"
    return cached(
        key, _FACETS_TTL_SECONDS,
        lambda: get_crm_store().facet_values(org, viewer_id=viewer, is_admin=is_admin),
    )


@router.get("/posted-dates")
def opportunity_posted_dates(
    filters: dict = Depends(_list_filters),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Distinct posted dates across the active filter — for the calendar dots across all pages."""
    org, viewer, is_admin = _org_scope(current_user)
    return {"dates": get_crm_store().posted_dates(org, viewer_id=viewer, is_admin=is_admin, **filters)}


class AssignRequest(BaseModel):
    user_ids: list[str]


@router.post("/{opportunity_id}/assign")
def assign_opportunity(
    opportunity_id: str,
    req: AssignRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Assign an opportunity to members (by user id). Admin only. Empty list = unassign.

    Emails each NEWLY-added member (not those already assigned) that it's now theirs.
    """
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only an admin can assign opportunities")
    crm = get_crm_store()
    organization_id = str(current_user["organization_id"])
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    previous = set(opp.get("assigned_to") or [])
    crm.set_assignment(opportunity_id, organization_id, req.user_ids)

    new_ids = [u for u in req.user_ids if u not in previous]
    if new_ids:
        from tasks.notify_tasks import notify_assignment_task  # lazy: avoid task import cycle

        assigned_by = (
            f"{current_user.get('firstName', '')} {current_user.get('lastName', '')}".strip()
            or current_user.get("email")
        )
        notify_assignment_task.delay(
            new_ids, opp.get("title") or "an opportunity", opp.get("link"), assigned_by
        )
    return {"opportunity_id": opportunity_id, "assigned_to": req.user_ids, "notified": len(new_ids)}


class ContactIn(BaseModel):
    name: str
    email: str | None = None
    company: str | None = None
    title: str | None = None
    relevance_score: int | None = None
    reason: str | None = None
    suggested_outreach: str | None = None
    source: str | None = None  # "manual" when a rep added the contact by hand


class ContactsUpdate(BaseModel):
    contacts: list[ContactIn]


@router.put("/{opportunity_id}/contacts")
def update_contacts(
    opportunity_id: str,
    req: ContactsUpdate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Replace an opportunity's contact list. The Relation agent populates it; the Contacts
    tab lets a rep curate it — add someone the graph search missed, or drop a bad match.
    The UI sends the WHOLE list it wants to keep, so add and remove are the same write."""
    crm = get_crm_store()
    organization_id = str(current_user["organization_id"])
    if crm.get_opportunity(opportunity_id, organization_id) is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    contacts = [c.model_dump(exclude_none=True) for c in req.contacts]
    crm.set_recommended_contacts(opportunity_id, contacts)
    return {"opportunity_id": opportunity_id, "recommended_contacts": contacts}


@router.post("/analyze/run")
def run_analyst(current_user: dict = Depends(get_current_user)) -> dict:
    """Phase 1 — kick off the Analyst on this org's unanalyzed opportunities (Celery)."""
    task = run_analyst_batch.delay(str(current_user["organization_id"]), requested=True)
    return {"task_id": task.id}


class AnalyzeSelectedRequest(BaseModel):
    ids: list[str]


@router.post("/analyze/selected")
def run_analyst_selected(
    req: AnalyzeSelectedRequest, current_user: dict = Depends(get_current_user)
) -> dict:
    """Analyze ONLY the opportunities the user hand-picked from the SAM.gov pull.

    Each id is verified to belong to the caller's org before it's dispatched, so a
    user can't queue analysis on another org's records.
    """
    crm = get_crm_store()
    organization_id = str(current_user["organization_id"])
    # One query for all of them, read as a stream: each record carries its document text, so
    # they are handed to the worker one at a time and never all held in memory together.
    started = 0
    for opp in crm.opportunities_in(req.ids, organization_id):
        analyze_opportunity_task.delay(opp, requested=True)
        started += 1
    return {"started": started, "requested": len(req.ids)}


@router.get("/{opportunity_id}/sharepoint-files")
def sharepoint_files(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """List the Bid folder's contents LIVE from SharePoint (grouped client-side by subfolder).

    This is the read half of the two-way sync: a file a human drops into the SharePoint
    folder shows up here automatically. Returns {connected, folder, files:[…]}.
    """
    crm = get_crm_store()
    org = str(current_user["organization_id"])
    opp = crm.get_opportunity(opportunity_id, org)
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    folder = opp.get("sharepoint_folder")
    if not folder:
        return {"connected": False, "folder": None, "files": []}
    from utils.file_store import list_bid_documents
    from utils.sharepoint_writer import SharePointNotConnectedError, SharePointReadError

    try:
        files = list_bid_documents(org, folder)
    except SharePointNotConnectedError:
        # A Bid folder exists but SharePoint has since been disconnected — don't pretend "empty".
        return {"connected": False, "folder": folder, "files": [],
                "error": "Your file storage is disconnected — reconnect it to see this folder's files."}
    except SharePointReadError as exc:
        return {"connected": True, "folder": folder, "files": [], "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — surface as empty, don't 500 the detail view
        logger.warning("Live SharePoint listing failed for opp %s: %s", opportunity_id, exc)
        return {"connected": True, "folder": folder, "files": [], "error": "Couldn't read this folder just now."}
    from utils.pricing_view import can_see_pricing, price_documents

    if not can_see_pricing(current_user):
        _, hidden = price_documents(org, opportunity_id)
        files = [f for f in files if f.get("id") not in hidden]
    return {"connected": True, "folder": folder, "files": files}


class SetDecisionRequest(BaseModel):
    decision: str  # "Bid" | "Watch" | "No-Bid"


class RestrictedRequest(BaseModel):
    to: list[str]
    subject: str
    body: str


@router.post("/{opportunity_id}/restricted-documents/check")
def check_restricted_documents(opportunity_id: str,
                               current_user: dict = Depends(get_current_user)) -> dict:
    """Look again for solicitation documents SAM.gov withholds (CUI, by request) and redraft the
    request. The Analyst does this on its own after a Bid; this is the on-demand version."""
    org = str(current_user["organization_id"])
    if get_crm_store().get_opportunity(opportunity_id, org) is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    from agent.restricted_docs import check_opportunity

    return {"restricted_documents": check_opportunity(opportunity_id, org)}


@router.post("/{opportunity_id}/restricted-documents/outlook")
def draft_restricted_request(opportunity_id: str, body: RestrictedRequest,
                             current_user: dict = Depends(get_current_user)) -> dict:
    """Put the document request in the user's OWN Outlook Drafts. It is never sent from here."""
    org = str(current_user["organization_id"])
    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, org)
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    to = [t.strip() for t in body.to if t.strip()]
    if not to or not body.subject.strip():
        raise HTTPException(status_code=400, detail="The email needs a recipient and a subject.")
    email = (current_user.get("email") or "").lower()
    name = " ".join(x for x in (current_user.get("firstName"), current_user.get("lastName")) if x)
    text = body.body.replace("[Insert your email]", email or "[Insert your email]")
    if name:
        text = text.replace("[Insert your name]", name)
    from utils.outlook_draft import OutlookNotConnected, create_draft

    try:
        draft = create_draft(email, to, body.subject, text, [])
    except OutlookNotConnected:
        raise HTTPException(status_code=409, detail="Connect Outlook first (Contacts page).")
    except Exception as exc:  # noqa: BLE001
        logger.error("Restricted-documents draft failed for %s: %s", opportunity_id, exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Outlook couldn't create the draft. Please try again.")
    prior = opp.get("restricted_documents") or {}
    # A fresh draft covers what the notice lists now: newly listed documents count as requested.
    documents = list(dict.fromkeys([*(prior.get("documents") or []), *(prior.get("new_documents") or [])]))
    request = {**prior, "documents": documents, "new_documents": [], "request_to": to[0],
               "subject": body.subject, "body": text, "status": "draft_created"}
    crm.set_restricted_documents(opportunity_id, org, request)
    return {"created": True, "web_link": draft.get("web_link")}


@router.post("/{opportunity_id}/decision")
def set_decision(
    opportunity_id: str,
    req: SetDecisionRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Human override of the Analyst's verdict — flip an opportunity between
    Bid / Watch / No-Bid. Bid enables the capture flow; No-Bid/Watch disable it."""
    decision = req.decision.strip()
    if decision not in ("Bid", "Watch", "No-Bid"):
        raise HTTPException(status_code=400, detail="decision must be Bid, Watch, or No-Bid")
    crm = get_crm_store()
    organization_id = str(current_user["organization_id"])
    ok = crm.set_decision(opportunity_id, organization_id, decision)
    if not ok:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    # The moment an opportunity becomes a Bid, provision its SharePoint folder tree
    # (idempotent + a graceful no-op if SharePoint isn't connected). Non-blocking.
    if decision == "Bid":
        # Work out what this bid must submit while the rep gets on with it.
        from tasks.requirements_tasks import queue_read

        queue_read(opportunity_id, organization_id)

        try:
            from tasks.sharepoint_tasks import provision_bid_folders_task

            provision_bid_folders_task.delay(organization_id, opportunity_id)
        except Exception as exc:  # noqa: BLE001 — never fail the decision on dispatch trouble
            logger.warning("Could not dispatch Bid folder provisioning for %s: %s", opportunity_id, exc)

    return {"opportunity_id": opportunity_id, "bid_decision": decision, "overridden": True}


class SetOutcomeRequest(BaseModel):
    # None clears a recorded outcome (back to the stage the verdict implies).
    outcome: str | None = None


_OUTCOMES_NEEDING_BID = ("Submitted", "Won", "Lost")


@router.post("/{opportunity_id}/outcome")
def set_outcome(
    opportunity_id: str,
    req: SetOutcomeRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Record what happened to a bid: Submitted, Won, Lost, or Cancelled (or clear it).

    Submitted / Won / Lost only make sense for something we bid on, so they require the Bid
    verdict; Cancelled (the government called it off) can be recorded on anything. Won creates
    the contract — once; clearing or re-marking an outcome later never deletes it.
    """
    from models.opportunity import OUTCOME_STAGES

    outcome = (req.outcome or "").strip() or None
    if outcome is not None and outcome not in OUTCOME_STAGES:
        raise HTTPException(status_code=400, detail="Outcome must be Submitted, Won, Lost or Cancelled.")
    crm = get_crm_store()
    organization_id = str(current_user["organization_id"])
    opp = crm.get_opportunity(opportunity_id, organization_id)
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    if outcome in _OUTCOMES_NEEDING_BID and opp.get("bid_decision") != "Bid":
        raise HTTPException(status_code=400, detail="Mark it Bid first, then record the outcome.")

    updated = crm.set_outcome(opportunity_id, organization_id, outcome)
    if updated is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    contract_id = None
    if outcome == "Won":
        from client.contract_store import get_contract_store

        contract, created = get_contract_store().create_from_opportunity(
            {**opp, "id": opportunity_id}, created_by=str(current_user["_id"])
        )
        contract_id = (contract or {}).get("id")
        # Read the bid's files for the contract's deliverables straight away (suggestions only;
        # a person accepts each one).
        if created and contract_id:
            from tasks.contract_tasks import queue_read

            get_contract_store().set_reading(contract_id, organization_id, "reading")
            queue_read(contract_id, organization_id)
        # The contract works out of the bid's folder. If the bid never got one (it was marked
        # Bid before storage was connected), ask for it now; the contract picks it up on read.
        if created and not opp.get("sharepoint_folder"):
            try:
                from tasks.sharepoint_tasks import provision_bid_folders_task

                provision_bid_folders_task.delay(organization_id, opportunity_id)
            except Exception:  # noqa: BLE001 — the contract exists either way
                logger.exception("Could not dispatch folder provisioning for won bid %s", opportunity_id)

    # An outcome ends (or reopens) the pursuit's to-do chain on Today.
    try:
        from tasks.action_plan_tasks import request_replan

        request_replan(organization_id)
    except Exception:  # noqa: BLE001 — Today catches up at its daily run
        logger.exception("Could not request a replan after outcome on %s", opportunity_id)

    return {"opportunity_id": opportunity_id, "stage": updated.get("stage"), "contract_id": contract_id}


@router.post("/{opportunity_id}/approve-capture")
def approve_capture(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Human approves ONE opportunity → immediately runs the Capture agent for that one.

    Marks it approved (the gate), then fires the Capture agent for just this opportunity.
    The CRM contact search runs against the APPROVING employee's own network (their email
    from the JWT). Other opportunities are untouched.
    """
    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, str(current_user["organization_id"]))
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    crm.mark_capture_approved(opportunity_id)
    opp["capture_approved"] = True
    employee_email = current_user["email"].lower()
    # In parallel: Capture agent (strategy + deliverables)  ||  CRM contact search. Both are
    # owner-scoped to the approving employee (SharePoint past-performance + contact network).
    task = group(
        capture_task.s(opp, employee_email),
        recommend_contacts_task.s(opp, employee_email),
    ).apply_async()
    return {
        "opportunity_id": opportunity_id,
        "capture_approved": True,
        "capture_started": True,
        "task_id": task.id,
    }


@router.post("/{opportunity_id}/outreach")
def run_outreach(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Run the Mail Agent over this opportunity's recommended contacts.

    Generates one outreach draft per emailable contact (in parallel) and stores
    them on the opportunity. The UI polls `outreach_drafted_at`, then renders each
    draft as a mail artifact with a Send button. Nothing is sent here.
    The acting employee is taken from the JWT (NOT the request body) and scopes the
    agent's SharePoint search to documents that employee may read — so the RBAC
    filter can't be bypassed by spoofing an email.
    """
    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, str(current_user["organization_id"]))
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    emailable = [c for c in (opp.get("recommended_contacts") or []) if c.get("email")]
    employee_email = current_user["email"].lower()
    task = draft_outreach_task.delay(opp, employee_email=employee_email)
    return {
        "opportunity_id": opportunity_id,
        "outreach_started": True,
        "contacts": len(emailable),
        "task_id": task.id,
    }


class OutreachOneRequest(BaseModel):
    email: str


@router.post("/{opportunity_id}/outreach/one")
def run_outreach_one(
    opportunity_id: str,
    req: OutreachOneRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Regenerate the outreach draft for ONE contact on this opportunity."""
    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, str(current_user["organization_id"]))
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    target = req.email.strip().lower()
    contact = next(
        (c for c in (opp.get("recommended_contacts") or [])
         if (c.get("email") or "").lower() == target),
        None,
    )
    if contact is None:
        raise HTTPException(status_code=404, detail="Contact not found on this opportunity")

    task = draft_one_outreach_task.delay(opp, contact, employee_email=current_user["email"].lower())
    return {"opportunity_id": opportunity_id, "email": req.email, "task_id": task.id, "started": True}


@router.post("/capture/run")
def run_capture(current_user: dict = Depends(get_current_user)) -> dict:
    """Kick off the capture pipeline for this org's approved, not-yet-captured opportunities."""
    task = run_capture_batch.delay(str(current_user["organization_id"]))
    return {"task_id": task.id}


# NOTE: declared LAST so the single-segment path param doesn't shadow the static GET routes
# above (/page, /counts, /facets, /posted-dates) — FastAPI matches in declaration order.
@router.get("/{opportunity_id}")
def get_opportunity_detail(
    opportunity_id: str, current_user: dict = Depends(get_current_user)
) -> dict:
    """The FULL enriched opportunity (documents/calls/tasks + heavy fields) for the detail pane —
    fetched only when a row is opened, so the list stays slim."""
    crm = get_crm_store()
    org = str(current_user["organization_id"])
    opp = crm.get_opportunity_enriched(opportunity_id, org)
    if opp is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    # Member-visibility parity: a non-admin can't open an opp assigned away from them.
    if current_user.get("role") != "admin":
        assigned = opp.get("assigned_to") or []
        if assigned and str(current_user["_id"]) not in assigned:
            raise HTTPException(status_code=404, detail="Opportunity not found")
    from utils.pricing_view import can_see_pricing, price_documents

    if not can_see_pricing(current_user):
        hidden, _ = price_documents(org, opportunity_id)
        opp["documents"] = [d for d in opp.get("documents") or [] if str(d.get("id")) not in hidden]
    return opp
