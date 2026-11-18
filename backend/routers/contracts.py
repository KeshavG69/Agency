"""Contracts API — the work after a win (records, deliverables, submissions).

Every route is org-scoped, and reads also apply the opportunity visibility rule (assigned
members + admins). Errors return plain sentences; details go to the log, never the response.
"""
from __future__ import annotations

import logging
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from auth.dependencies import get_current_user
from client.contract_store import get_contract_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/contracts", tags=["contracts"])

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _who(user: dict) -> tuple[str, str, bool]:
    return str(user["organization_id"]), str(user["_id"]), user.get("role") == "admin"


def _replan(org: str) -> None:
    """Contract work shows on Today; ask the (debounced) planner to catch up."""
    try:
        from tasks.action_plan_tasks import request_replan

        request_replan(org)
    except Exception:  # noqa: BLE001 — Today catches up at its daily run
        logger.exception("Could not request a replan for org %s", org)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Contract not found.")


# ---- request bodies --------------------------------------------------------------------

class Value(BaseModel):
    obligated: float | None = Field(None, ge=0)
    current: float | None = Field(None, ge=0)
    ceiling: float | None = Field(None, ge=0)


class Pop(BaseModel):
    start: str | None = None
    end: str | None = None
    potential_end: str | None = None

    @field_validator("start", "end", "potential_end")
    @classmethod
    def _iso(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not _DATE.match(v):
            raise ValueError("Dates must be YYYY-MM-DD.")
        return v


class Contact(BaseModel):
    role: str = Field(min_length=1, max_length=80)
    side: Literal["ours", "government"]
    name: str | None = Field(None, max_length=120)


class ContractFields(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    number: str | None = Field(None, max_length=80)
    agency: str | None = Field(None, max_length=300)
    role: Literal["prime", "sub"] | None = None
    contract_type: str | None = Field(None, max_length=80)
    naics: str | None = Field(None, max_length=12)
    value: Value | None = None
    pop: Pop | None = None
    contacts: list[Contact] | None = Field(None, max_length=20)


class NewContract(ContractFields):
    title: str = Field(min_length=1, max_length=300)


class NewDeliverable(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    cdrl: str | None = Field(None, max_length=20)
    recipient: str = Field("COR", min_length=1, max_length=80)
    frequency: Literal["monthly", "quarterly", "once", "as_required"]
    due_day: int | None = Field(None, ge=1, le=28)
    due: str | None = None  # for "once"

    @field_validator("due")
    @classmethod
    def _iso(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        if not _DATE.match(v):
            raise ValueError("Dates must be YYYY-MM-DD.")
        return v


class StatusChange(BaseModel):
    status: Literal[
        "not_started", "in_progress", "submitted", "under_review", "accepted", "rejected", "canceled",
    ]


def _dump(model: BaseModel) -> dict:
    """Only the fields the caller actually sent (so a PATCH never blanks the rest)."""
    return model.model_dump(exclude_unset=True)


# ---- routes ----------------------------------------------------------------------------

@router.get("")
def list_contracts(
    opportunity_id: str | None = None, current_user: dict = Depends(get_current_user)
) -> dict:
    """The org's contracts (visible to the caller). `opportunity_id` narrows it to the contract
    won from that bid — how a won deal's page finds its contract."""
    org, viewer, is_admin = _who(current_user)
    return {"items": get_contract_store().list(org, viewer, is_admin, opportunity_id=opportunity_id)}


@router.get("/{contract_id}")
def get_contract(contract_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    contract = store.get(contract_id, org, viewer, is_admin)
    if contract is None:
        raise _not_found()
    # Won before its bid's folder existed (folder creation runs in the background): pick the
    # folder up from the bid now that it's there.
    if not contract.get("sharepoint_folder") and contract.get("opportunity_id"):
        from client.crm_store import get_crm_store

        opp = get_crm_store().get_opportunity(contract["opportunity_id"], org)
        folder = (opp or {}).get("sharepoint_folder")
        if folder:
            store.backfill_folder(contract["id"], folder)
            contract["sharepoint_folder"] = folder
    return contract


@router.post("")
def create_contract(body: NewContract, current_user: dict = Depends(get_current_user)) -> dict:
    org, viewer, _ = _who(current_user)
    return get_contract_store().create(org, _dump(body), created_by=viewer)


@router.patch("/{contract_id}")
def update_contract(
    contract_id: str, body: ContractFields, current_user: dict = Depends(get_current_user)
) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    if store.get(contract_id, org, viewer, is_admin) is None:
        raise _not_found()
    fields = _dump(body)
    if "title" in fields and not fields["title"]:
        raise HTTPException(status_code=400, detail="A contract needs a title.")
    updated = store.update(contract_id, org, fields)
    if updated is None:
        raise _not_found()
    _replan(org)
    return updated


@router.post("/{contract_id}/deliverables")
def add_deliverable(
    contract_id: str, body: NewDeliverable, current_user: dict = Depends(get_current_user)
) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    if store.get(contract_id, org, viewer, is_admin) is None:
        raise _not_found()
    d = _dump(body)
    d.setdefault("frequency", body.frequency)
    d.setdefault("recipient", body.recipient)
    if body.frequency in ("monthly", "quarterly") and not body.due_day:
        d["due_day"] = 10
    updated = store.add_deliverable(contract_id, org, d)
    if updated is None:
        raise _not_found()
    _replan(org)
    return updated


@router.delete("/{contract_id}/deliverables/{deliverable_id}")
def delete_deliverable(
    contract_id: str, deliverable_id: str, current_user: dict = Depends(get_current_user)
) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    if store.get(contract_id, org, viewer, is_admin) is None:
        raise _not_found()
    updated = store.delete_deliverable(contract_id, org, deliverable_id)
    if updated is None:
        raise _not_found()
    _replan(org)
    return updated


@router.patch("/{contract_id}/deliverables/{deliverable_id}/submissions/{submission_id}")
def set_submission_status(
    contract_id: str,
    deliverable_id: str,
    submission_id: str,
    body: StatusChange,
    current_user: dict = Depends(get_current_user),
) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    if store.get(contract_id, org, viewer, is_admin) is None:
        raise _not_found()
    updated = store.set_submission_status(contract_id, org, deliverable_id, submission_id, body.status)
    if updated is None:
        raise HTTPException(status_code=404, detail="That deliverable or submission wasn't found.")
    _replan(org)
    return updated


# ---- AI reading --------------------------------------------------------------------------

@router.post("/{contract_id}/read")
def read_contract(contract_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Have the AI read the won bid's files and suggest this contract's deliverables."""
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    contract = store.get(contract_id, org, viewer, is_admin)
    if contract is None:
        raise _not_found()
    if not contract.get("opportunity_id"):
        raise HTTPException(
            status_code=400,
            detail="This contract wasn't won through the pipeline, so there are no bid files to read.",
        )
    from tasks.contract_tasks import queue_read

    store.set_reading(contract_id, org, "reading")
    if not queue_read(contract_id, org):
        store.set_reading(contract_id, org, "failed", message="Couldn't start reading. Try again.")
        raise HTTPException(status_code=503, detail="Couldn't start reading. Try again.")
    return store.get(contract_id, org, viewer, is_admin)


@router.post("/{contract_id}/suggestions/{suggestion_id}/{decision}")
def resolve_suggestion(
    contract_id: str,
    suggestion_id: str,
    decision: Literal["accept", "dismiss"],
    current_user: dict = Depends(get_current_user),
) -> dict:
    org, viewer, is_admin = _who(current_user)
    store = get_contract_store()
    if store.get(contract_id, org, viewer, is_admin) is None:
        raise _not_found()
    updated = store.resolve_suggestion(contract_id, org, suggestion_id, decision == "accept")
    if updated is None:
        raise HTTPException(status_code=404, detail="That suggestion was already handled.")
    if decision == "accept":
        _replan(org)
    return updated
