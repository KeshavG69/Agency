"""A bid's market intelligence: read it, or research it again."""
from fastapi import APIRouter, Depends, HTTPException

from auth.dependencies import get_current_user
from client.market_store import get_market_store
from client.requirements_store import get_requirements_store
from routers.requirements import _scope

router = APIRouter(prefix="/api/opportunities/{opportunity_id}/market", tags=["market"])


@router.get("")
def get_market(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    row = get_market_store().get(org, opportunity_id) or {"status": None}
    row.pop("cost", None)
    return row


@router.post("/build")
def build_market(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Research, or research again, from the solicitation text already read."""
    org = _scope(opportunity_id, current_user)
    if not get_requirements_store().source_text(org, opportunity_id).strip():
        raise HTTPException(status_code=400, detail="Open What to submit first, so Collecct can read the solicitation.")
    from tasks.market_tasks import queue_build

    queue_build(opportunity_id, org)
    row = get_market_store().get(org, opportunity_id) or {}
    row.pop("cost", None)
    return row
