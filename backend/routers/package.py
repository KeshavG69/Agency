"""An opportunity's whole bid package: its review (scorecard, what the company must supply), and
building it. The documents themselves are on the requirements checklist."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.dependencies import get_current_user
from client.package_store import BUILDING, get_package_store
from client.requirements_store import get_requirements_store
from routers.requirements import _reader, _scope

router = APIRouter(prefix="/api/opportunities/{opportunity_id}/package", tags=["package"])

_STUCK = timedelta(minutes=75)  # a build that hasn't moved a stage in this long died with its worker
# The same, for a solution being settled on its own. Not shorter: a plan run sits on one stage for
# its whole model call, and freeing one that is still alive lets a build pay for a second plan.
_PLAN_STUCK = _STUCK
# A running build stamps its row every 20 seconds (tasks/package_tasks.keep_alive). Five minutes
# without a stamp is a dead worker, not a slow model call. Until the worker has picked the build
# up there is no stamp yet, and the long limit above still applies.
_SILENT = timedelta(minutes=5)


def _dead(row: dict, pre: str, limit: timedelta) -> bool:
    if row.get(pre + "status") != BUILDING:
        return False
    beat = row.get(pre + "beat_at")
    return _old(beat, _SILENT) if beat else _old(row.get(pre + "stage_at"), limit)


def _old(at, limit: timedelta) -> bool:
    if not at:
        return False
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - at > limit


def _row(org: str, opportunity_id: str) -> dict:
    store = get_package_store()
    row = store.get(org, opportunity_id) or {"status": None}
    if _dead(row, "", _STUCK):
        store.mark_failed(org, opportunity_id, "The build was interrupted (the server restarted). Build it again. "
                                               "Documents already written are kept.")
        row = store.get(org, opportunity_id) or row
    if _dead(row, "plan_", _PLAN_STUCK):
        store.plan_done(org, opportunity_id, "Building the solution was interrupted (the server restarted). Build it again.")
        row = store.get(org, opportunity_id) or row
    return row


@router.get("")
def get_package(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    return _row(_scope(opportunity_id, current_user), opportunity_id)


@router.post("/build")
def build_package(opportunity_id: str, fresh: bool = False,
                  current_user: dict = Depends(get_current_user)) -> dict:
    """Write every round's documents from one plan, then check and grade them. A second build
    keeps the plan and every document whose instructions haven't changed; `fresh` starts over
    (a new plan and every document rewritten), for when the company's library has changed."""
    org = _scope(opportunity_id, current_user)
    if not get_requirements_store().source_text(org, opportunity_id).strip():
        raise HTTPException(status_code=400, detail="Open the Requirements tab first, so Collecct can read the solicitation.")
    _row(org, opportunity_id)  # first frees a build that died with its worker
    if not get_package_store().claim_build(org, opportunity_id, "Queued"):
        busy = (get_package_store().get(org, opportunity_id) or {}).get("plan_status") == BUILDING
        raise HTTPException(status_code=409, detail="The solution is being built. Write the documents when it is ready."
                            if busy else "This package is already being built.")
    from tasks.action_plan_tasks import plan_org_actions
    from tasks.package_tasks import queue_build

    # Starting the build is the person agreeing the list of documents: there is no separate
    # approval step. It also closes the "check what this requires" card on Today.
    get_requirements_store().approve(org, opportunity_id, (current_user.get("email") or "").lower())
    plan_org_actions.delay(org)
    queue_build(opportunity_id, org, _reader(current_user), fresh)
    return _row(org, opportunity_id)


# ---- the solution: the one plan every document is written from (the Solution tab) -----------

@router.post("/plan")
def build_plan(opportunity_id: str, fresh: bool = False,
               current_user: dict = Depends(get_current_user)) -> dict:
    """Settle the bid's solution now, without writing a document. The build that follows keeps
    it. `fresh` replaces a solution already settled, a person's changes to it included."""
    org = _scope(opportunity_id, current_user)
    if not get_requirements_store().source_text(org, opportunity_id).strip():
        raise HTTPException(status_code=400, detail="Open the Requirements tab first, so Collecct can read the solicitation.")
    row = _row(org, opportunity_id)  # first frees a run that died with its worker
    if row.get("plan") and not fresh:
        return row  # already settled: nothing to pay for twice
    if not get_package_store().claim_plan(org, opportunity_id, "Queued"):
        raise HTTPException(status_code=409, detail="Something is already running on this bid. Try again when it finishes.")
    from tasks.package_tasks import plan_package_task

    plan_package_task.delay(opportunity_id, org, _reader(current_user), fresh)
    return _row(org, opportunity_id)


class PlanEdit(BaseModel):
    plan: dict


@router.patch("/plan")
def edit_plan(opportunity_id: str, body: PlanEdit, current_user: dict = Depends(get_current_user)) -> dict:
    """Save a person's changes to the solution. The documents already written are left as they
    are; the next build rewrites them from the changed plan."""
    from agent.master_plan import MasterPlan, apply_edits, plan_text

    org = _scope(opportunity_id, current_user)
    store = get_package_store()
    row = _row(org, opportunity_id)
    if not row.get("plan"):
        raise HTTPException(status_code=404, detail="There is no solution to change yet. Build it first.")
    busy = HTTPException(status_code=409, detail="This bid is being worked on right now. Change the solution when that finishes.")
    if BUILDING in (row.get("status"), row.get("plan_status")):
        raise busy
    try:
        plan = apply_edits(MasterPlan(**row["plan"]), body.plan)
    except Exception:  # noqa: BLE001 — a malformed request, never a raw error to the browser
        raise HTTPException(status_code=400, detail="Those changes couldn't be read. Reload the page and try again.")
    if not store.edit_plan(org, opportunity_id, {
        "plan": plan.model_dump(), "plan_text": plan_text(plan),
        "plan_edited_at": datetime.now(timezone.utc), "plan_edited_by": (current_user.get("email") or "").lower(),
    }):
        raise busy
    return _row(org, opportunity_id)
