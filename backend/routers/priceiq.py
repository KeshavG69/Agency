"""PriceIQ: connect an organisation's own pricing account, and price a bid with it.

Connecting is an admin's job (Organisation settings): they paste a key made in PriceIQ. Pricing
a bid is its own click on a pricing line of the checklist, never part of building the package,
because PriceIQ may charge the organisation for each proposal: the person sees what it will
cost and confirms first.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.dependencies import get_current_user, require_admin
from utils.pricing_view import guarded, need_pricing
from client import priceiq
from client.crm_store import get_crm_store
from client.requirements_store import get_requirements_store

router = APIRouter(tags=["priceiq"])


class Key(BaseModel):
    api_key: str


def _say(exc: priceiq.PriceIQError, code: int = 409) -> HTTPException:
    return HTTPException(status_code=code, detail=str(exc))  # already a plain sentence


@router.get("/api/organizations/me/priceiq")
def connection(current_user: dict = Depends(get_current_user)) -> dict:
    return priceiq.connection(str(current_user["organization_id"]))


@router.put("/api/organizations/me/priceiq")
def connect(body: Key, current_user: dict = Depends(require_admin)) -> dict:
    try:
        return priceiq.connect(str(current_user["organization_id"]), body.api_key,
                               (current_user.get("email") or "").lower())
    except priceiq.PriceIQError as exc:
        raise _say(exc, 400)


@router.delete("/api/organizations/me/priceiq")
def disconnect(current_user: dict = Depends(require_admin)) -> dict:
    return priceiq.disconnect(str(current_user["organization_id"]))


def _scope(opportunity_id: str, user: dict) -> str:
    org = str(user["organization_id"])
    if get_crm_store().get_opportunity(opportunity_id, org) is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return org


@router.get("/api/opportunities/{opportunity_id}/pricing/quote")
def quote(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """What pricing this bid will cost in PriceIQ, shown before the person confirms."""
    org = _scope(opportunity_id, current_user)
    try:
        quoted = priceiq.quote(org)
    except priceiq.PriceIQError as exc:
        raise _say(exc)
    # Which files will be sent: chosen by the agent when the package was built, never by a person.
    from client.package_store import get_package_store
    from tasks.pricing_tasks import pricing_text

    bid = (get_package_store().get(org, opportunity_id, full=True) or {}).get("bid") or {}
    _, files = pricing_text(get_requirements_store().source_text(org, opportunity_id), bid.get("pricing_files"))
    return {**quoted, "files": files, "files_chosen": bool(bid.get("pricing_files")),
            "files_why": bid.get("pricing_why") or ""}


@router.post("/api/opportunities/{opportunity_id}/requirements/items/{item_id}/price")
@guarded
def price(opportunity_id: str, item_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Price this bid with PriceIQ. The person has seen the cost (quote) and confirmed."""
    org = _scope(opportunity_id, current_user)
    need_pricing(current_user)
    store = get_requirements_store()
    row = store.get(org, opportunity_id) or {}
    item = next((i for i in row.get("items") or [] if i.get("id") == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    if item.get("production") != "price":
        raise HTTPException(status_code=400, detail="Only a pricing line can be priced with PriceIQ.")
    if not priceiq.connection(org)["connected"]:
        raise HTTPException(status_code=409, detail=priceiq.NOT_CONNECTED)
    if not store.source_text(org, opportunity_id).strip():
        raise HTTPException(status_code=400, detail="Collecct hasn't read this solicitation yet. Wait for the list to load.")
    from tasks.pricing_tasks import claim, price_item_task

    if not claim(org, opportunity_id, item_id, (current_user.get("email") or "").lower()):
        raise HTTPException(status_code=409, detail="This bid is already being priced.")
    done = item.get("pricing") or {}
    if done.get("status") == "priced" and done.get("file_note") and done.get("proposal_id"):
        # Priced, but the workbook never arrived (the advanced analysis couldn't be paid, or
        # there was nowhere to save it). Trying again finishes THAT proposal: the id is kept, so
        # nothing is uploaded and the basic price is not charged a second time.
        pass
    elif done.get("status") == "priced":
        # Pricing a priced bid again is a NEW proposal in PriceIQ (the person was told so and
        # confirmed). Without this the run would wait on the old proposal and change nothing.
        store.edit_item(org, opportunity_id, item_id, {"pricing.proposal_id": None})
    price_item_task.delay(opportunity_id, org, item_id)
    return store.get(org, opportunity_id) or {}


@router.post("/api/opportunities/{opportunity_id}/requirements/items/{item_id}/place-price")
@guarded
def place_price(opportunity_id: str, item_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Put the price this line already has into the file the government wants it in. Nothing is
    priced again and PriceIQ is not called, so this costs nothing there."""
    from datetime import datetime, timezone

    org = _scope(opportunity_id, current_user)
    need_pricing(current_user)
    store = get_requirements_store()
    row = store.get(org, opportunity_id) or {}
    item = next((i for i in row.get("items") or [] if i.get("id") == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    done = item.get("pricing") or {}
    if done.get("status") != "priced":
        raise HTTPException(status_code=400, detail="Price this bid first.")
    from tasks.pricing_tasks import PLACING, place_price_task

    at = done.get("placing_at")
    if at and datetime.now(timezone.utc) - (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) < PLACING:
        raise HTTPException(status_code=409, detail="The price is already being put in the government's file.")
    store.edit_item(org, opportunity_id, item_id, {"pricing.placing_at": datetime.now(timezone.utc)})
    place_price_task.delay(opportunity_id, org, item_id)
    return store.get(org, opportunity_id) or {}
