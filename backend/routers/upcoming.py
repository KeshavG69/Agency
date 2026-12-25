"""Upcoming bids API — contracts held by other firms that are about to end.

Org-scoped. Errors return plain sentences; details go to the log, never the response.
"""
from __future__ import annotations

import logging

from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.database import get_mongodb_client
from auth.dependencies import get_current_user, require_admin
from client.upcoming_store import get_upcoming_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/upcoming", tags=["upcoming"])


def _order(r: dict) -> tuple:
    """Likely recompetes first, then the best fit, then the soonest end date."""
    return (not r.get("likely_recompete"), -(r.get("score") or 0), r.get("end_date") or "9999")


def _row_out(r: dict) -> dict:
    """A found contract as the list shows it: readable title and holder beside the raw record."""
    from agent import pursuit as rules

    return {**r, "title": rules.pretty(r.get("description")) or r.get("award_id"),
            "recipient_name": rules.company_name(r.get("recipient"))}


@router.get("")
def list_upcoming(current_user: dict = Depends(get_current_user)) -> dict:
    org = str(current_user["organization_id"])
    store = get_upcoming_store()
    profile = store.profile(org)
    rows = [_row_out(r) for r in store.rows(org)]
    return {
        "contracts": sorted((r for r in rows if not r.get("ours")), key=_order),
        "ours": sorted((r for r in rows if r.get("ours")), key=lambda r: r.get("end_date") or "9999"),
        "profile": {
            "agencies": profile.get("agencies") or [],
            "size": profile.get("size"),
            "naics": profile.get("naics") or [],
            "past_awards": len(profile.get("past_awards") or []),
            "built_at": profile.get("built_at"),
        },
        "scan": profile.get("scan") or {"status": "never"},
        "pursuing": store.pursuits.count_documents({"organization_id": org, "status": {"$ne": "dropped"}}),
    }


@router.post("/scan")
def start_scan(current_user: dict = Depends(get_current_user)) -> dict:
    """Run the weekly scan now. A scan already running is left alone."""
    from tasks.upcoming_tasks import scan_org

    org = str(current_user["organization_id"])
    if not get_upcoming_store().begin_scan(org):
        return {"started": False, "running": True}
    try:
        scan_org.delay(org)
    except Exception:  # noqa: BLE001
        logger.exception("Could not queue the upcoming scan for org %s", org)
        get_upcoming_store().end_scan(org, "failed", "The scan could not start. Please try again.")
        raise HTTPException(status_code=503, detail="The scan could not start. Please try again.")
    return {"started": True, "running": True}


@router.post("/{key}/dismiss")
def dismiss(key: str, current_user: dict = Depends(get_current_user)) -> dict:
    if not get_upcoming_store().dismiss(str(current_user["organization_id"]), key):
        raise HTTPException(status_code=404, detail="Contract not found.")
    return {"dismissed": True}


class UpcomingSettings(BaseModel):
    """What the scan looks for. Leave a field empty to go back to what the past awards suggest."""
    agencies: list[str] | None = Field(default=None, max_length=20)
    min_value: float | None = Field(default=None, ge=0)
    max_value: float | None = Field(default=None, ge=0)


@router.put("/settings")
def save_settings(body: UpcomingSettings, current_user: dict = Depends(require_admin)) -> dict:
    if body.min_value and body.max_value and body.min_value > body.max_value:
        raise HTTPException(status_code=400, detail="The smallest size is larger than the largest.")
    value = {
        "agencies": [a.strip() for a in (body.agencies or []) if a and a.strip()],
        "min_value": body.min_value or None,
        "max_value": body.max_value or None,
    }
    db = get_mongodb_client().get_database()
    db["organizations"].update_one({"_id": ObjectId(str(current_user["organization_id"]))},
                                   {"$set": {"settings.upcoming": value}})
    return {"saved": True, "settings": value}


# ---- pursuits -------------------------------------------------------------------------------
# A contract somebody decided to go after. Kept out of the Pipeline until its re-bid exists:
# a record there with no notice behind it would be sent to the Analyst and the writers.

def _pursuit(org: str, key: str) -> dict:
    p = get_upcoming_store().pursuit(org, key)
    if not p:
        raise HTTPException(status_code=404, detail="That pursuit was not found.")
    return p


def _replan(org: str) -> None:
    """Bring Today's pursuit cards up to date. Only the pursuit cards: see plan_cards. Run after
    the response has been sent, so a click on the pursuit page does not wait for Today."""
    try:
        from client.pursuit_service import plan_cards

        plan_cards(org)
    except Exception:  # noqa: BLE001 — the daily plan catches up
        logger.exception("Could not refresh the pursuit cards for org %s", org)


def _check(org: str, key: str) -> None:
    """Look for the re-bid on SAM.gov and USAspending, then bring Today up to date. Runs after
    the response: it is a dozen outside calls. A failure leaves the check marked as failed, so
    the page stops waiting and says so."""
    from client.pursuit_service import run_check

    try:
        run_check(org, key)
    except Exception:  # noqa: BLE001
        logger.exception("The re-bid check failed for %s", key)
        get_upcoming_store().update_pursuit(org, key, {"$set": {
            "check.status": "failed",
            "check.errors": ["The check could not finish. Press Check now to try again."]}})
    _replan(org)


def _start_check(org: str, key: str, background: BackgroundTasks) -> None:
    get_upcoming_store().update_pursuit(org, key, {"$set": {"check.status": "running"}})
    background.add_task(_check, org, key)


def _patch(org: str, key: str, notices: bool = False) -> dict:
    """The part of the page a change can alter (see pursuit_service.patch)."""
    from client.pursuit_service import patch

    return patch(org, _pursuit(org, key), notices)


def _page(org: str, key: str) -> dict:
    from client.pursuit_service import page

    return page(org, _pursuit(org, key))


@router.get("/pursuits")
def list_pursuits(current_user: dict = Depends(get_current_user)) -> dict:
    from client import pursuit_service as svc

    org = str(current_user["organization_id"])
    pursuits = get_upcoming_store().list_pursuits(org)
    today = svc.today_utc()
    rows = [svc.summary(p, today) for p in pursuits]
    return {"pursuing": [r for r in rows if r["status"] != "dropped"],
            "stopped": [r for r in rows if r["status"] == "dropped"]}


@router.post("/{key}/pursue")
def pursue(key: str, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    """Start going after a found contract. Pressing it twice returns the same pursuit."""
    org = str(current_user["organization_id"])
    store = get_upcoming_store()
    existing = store.pursuit(org, key)
    if existing and existing.get("status") == "dropped":
        store.update_pursuit(org, key, {"$set": {"status": "pursuing"}})
    elif not existing:
        row = store.row(org, key)
        if not row:
            raise HTTPException(status_code=404, detail="That contract is no longer on the list. Scan again.")
        if row.get("ours"):
            raise HTTPException(status_code=400, detail="You already hold this contract.")
        if "vehicle_info" not in row:  # found by a scan from before vehicles were checked
            try:
                from agent.company_profile import _org
                from tasks.upcoming_tasks import annotate_vehicles, refresh_profile

                from utils import usaspending

                row.update(usaspending.award_detail(key))   # which vehicle, and whether it is multiple-award
                uei = ((_org(org) or {}).get("uei") or "").strip()
                past = refresh_profile(org, uei) if uei else []
                annotate_vehicles(org, [row], past)
            except Exception:  # noqa: BLE001 — the page then says the vehicle needs checking
                logger.exception("Could not look up the vehicle for %s", key)
        row.pop("status", None)
        store.start_pursuit(org, row, str(current_user["_id"]), current_user.get("email") or "")
    _start_check(org, key, background)   # which also brings Today up to date when it finishes
    return _page(org, key)


@router.get("/pursuits/{key}")
def get_pursuit(key: str, current_user: dict = Depends(get_current_user)) -> dict:
    return _page(str(current_user["organization_id"]), key)


@router.post("/pursuits/{key}/check")
def check_now(key: str, background: BackgroundTasks,
              current_user: dict = Depends(get_current_user)) -> dict:
    """Look again for the re-bid, now. The page shows "Checking…" until it is done."""
    org = str(current_user["organization_id"])
    _pursuit(org, key)
    _start_check(org, key, background)
    return _patch(org, key, notices=True)


class StepDone(BaseModel):
    done: bool = True


def set_step(org: str, key: str, step: str, done: bool, by: str) -> None:
    """Tick a step off, or put it back. Shared with Today's Done button."""
    from agent.pursuit import STEP_ORDER
    from client.upcoming_store import _now

    if step not in STEP_ORDER:
        raise HTTPException(status_code=400, detail="That step does not exist.")
    change = ({"$set": {f"steps.{step}": {"done_at": _now(), "done_by": by}}} if done
              else {"$unset": {f"steps.{step}": ""}})
    if not get_upcoming_store().update_pursuit(org, key, change):
        raise HTTPException(status_code=404, detail="That pursuit was not found.")


@router.post("/pursuits/{key}/steps/{step}")
def mark_step(key: str, step: str, body: StepDone, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    org = str(current_user["organization_id"])
    set_step(org, key, step, body.done, current_user.get("email") or "")
    background.add_task(_replan, org)
    return _patch(org, key)


class RoleChoice(BaseModel):
    role: str | None = None  # "prime", "sub", or null to clear


@router.post("/pursuits/{key}/role")
def choose_role(key: str, body: RoleChoice, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    """How the company will bid. Choosing answers "can we bid", so it ticks that step off."""
    from agent.pursuit import ROLES

    org = str(current_user["organization_id"])
    if body.role is not None and body.role not in ROLES:
        raise HTTPException(status_code=400, detail="Choose prime or subcontractor.")
    _pursuit(org, key)
    get_upcoming_store().update_pursuit(org, key, {"$set": {"role": body.role}})
    set_step(org, key, "qualify", body.role is not None, current_user.get("email") or "")
    background.add_task(_replan, org)
    return _patch(org, key)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/pursuits/{key}/notes")
def add_note(key: str, body: NoteIn, current_user: dict = Depends(get_current_user)) -> dict:
    import uuid

    from client.upcoming_store import _now

    org = str(current_user["organization_id"])
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Write something first.")
    note = {"id": uuid.uuid4().hex, "text": text, "by": current_user.get("email") or "", "at": _now()}
    if not get_upcoming_store().update_pursuit(org, key, {"$push": {"notes": note}}):
        raise HTTPException(status_code=404, detail="That pursuit was not found.")
    return _patch(org, key)


@router.delete("/pursuits/{key}/notes/{note_id}")
def delete_note(key: str, note_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = str(current_user["organization_id"])
    _pursuit(org, key)
    get_upcoming_store().update_pursuit(org, key, {"$pull": {"notes": {"id": note_id}}})
    return _patch(org, key)


@router.post("/pursuits/{key}/notices/{opportunity_id}/dismiss")
def dismiss_notice(key: str, opportunity_id: str, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    """This notice is not the re-bid. It stops being offered on this pursuit."""
    org = str(current_user["organization_id"])
    _pursuit(org, key)
    get_upcoming_store().update_pursuit(org, key, {"$addToSet": {"notices_dismissed": opportunity_id}})
    background.add_task(_replan, org)
    return _patch(org, key, notices=True)


class LinkIn(BaseModel):
    opportunity_id: str | None = None  # null removes the link


@router.post("/pursuits/{key}/link")
def link_bid(key: str, body: LinkIn, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    """Say which bid in the Pipeline is this contract's re-bid. From here the bid is worked there."""
    from client.crm_store import get_crm_store

    org = str(current_user["organization_id"])
    _pursuit(org, key)
    if body.opportunity_id:
        if not get_crm_store().opportunities_by_id(org, [body.opportunity_id], ("title",)):
            raise HTTPException(status_code=404, detail="That bid was not found in your Pipeline.")
        get_upcoming_store().update_pursuit(
            org, key, {"$set": {"linked_opportunity_id": body.opportunity_id, "status": "rfp_out"}})
        set_step(org, key, "find_rfp", True, current_user.get("email") or "")
    else:
        get_upcoming_store().update_pursuit(
            org, key, {"$set": {"linked_opportunity_id": None, "status": "pursuing"}})
        set_step(org, key, "find_rfp", False, current_user.get("email") or "")
    background.add_task(_replan, org)
    return _patch(org, key, notices=True)


@router.get("/pursuits/{key}/bids")
def find_bids(key: str, q: str = "", current_user: dict = Depends(get_current_user)) -> dict:
    """Search the Pipeline by title or solicitation number, to link a bid that was added by hand
    (an order request under a vehicle never appears on SAM.gov)."""
    import re

    from client.crm_store import get_crm_store

    org = str(current_user["organization_id"])
    _pursuit(org, key)
    term = q.strip()
    if len(term) < 3:
        return {"bids": []}
    rx = {"$regex": re.escape(term), "$options": "i"}
    cur = get_crm_store().opps.find(
        {"organization_id": org, "$or": [{"title": rx}, {"solicitation_number": rx}]},
        {"title": 1, "solicitation_number": 1, "agency": 1, "response_deadline": 1, "opp_type": 1},
    ).sort([("posted_date", -1)]).limit(8)
    return {"bids": [{"id": str(d["_id"]), "title": d.get("title"),
                      "solicitation_number": d.get("solicitation_number"),
                      "agency": (d.get("agency") or "").split("›")[-1].strip() or None,
                      "response_deadline": str(d.get("response_deadline") or "")[:10] or None,
                      "type": d.get("opp_type")} for d in cur]}


@router.post("/pursuits/{key}/stop")
def stop_pursuit(key: str, background: BackgroundTasks,
        current_user: dict = Depends(get_current_user)) -> dict:
    """Stop going after it. The pursuit and its notes are kept, and it can be picked up again."""
    org = str(current_user["organization_id"])
    _pursuit(org, key)
    get_upcoming_store().update_pursuit(org, key, {"$set": {"status": "dropped"}})
    background.add_task(_replan, org)
    return {"stopped": True}
