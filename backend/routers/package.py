"""An opportunity's whole bid package: its review (scorecard, what the company must supply), and
building it. The documents themselves are on the requirements checklist."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from auth.dependencies import get_current_user
from client.package_store import BUILDING, get_package_store
from client.requirements_store import get_requirements_store
from routers.requirements import _reader, _scope

router = APIRouter(prefix="/api/opportunities/{opportunity_id}/package", tags=["package"])

_STUCK = timedelta(minutes=75)  # a build that hasn't moved a stage in this long died with its worker


def _row(org: str, opportunity_id: str) -> dict:
    store = get_package_store()
    row = store.get(org, opportunity_id) or {"status": None}
    at = row.get("stage_at")
    if row.get("status") == BUILDING and at:
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - at > _STUCK:
            store.mark_failed(org, opportunity_id, "The build was interrupted (the server restarted). Build it again.")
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
        raise HTTPException(status_code=409, detail="This package is already being built.")
    from tasks.action_plan_tasks import plan_org_actions
    from tasks.package_tasks import queue_build

    # Starting the build is the person agreeing the list of documents: there is no separate
    # approval step. It also closes the "check what this requires" card on Today.
    get_requirements_store().approve(org, opportunity_id, (current_user.get("email") or "").lower())
    plan_org_actions.delay(org)
    queue_build(opportunity_id, org, _reader(current_user), fresh)
    return _row(org, opportunity_id)
