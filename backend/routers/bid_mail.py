"""A bid's Emails tab: the signed-in person's own mail that belongs to the bid. Read only: a row
opens the mail in Outlook, and nothing here sends, moves or deletes a mail."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.dependencies import get_current_user
from client.bid_mail_store import get_bid_mail_store
from routers.requirements import _scope

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/opportunities/{opportunity_id}/emails", tags=["bid-mail"])

_STUCK = timedelta(minutes=10)


def _me(user: dict) -> str:
    return (user.get("email") or "").lower()


def _connected(email: str) -> bool:
    from utils.composio_utils import connection_status

    try:
        return bool((connection_status("outlook", user_id=email) or {}).get("connected"))
    except Exception:  # noqa: BLE001
        logger.warning("Bid mail: couldn't check the Outlook connection for %s", email)
        return False


def _view(org: str, opportunity_id: str, email: str) -> dict:
    store = get_bid_mail_store()
    scan = store.scan(email, opportunity_id) or {}
    looking = scan.get("status") == "looking"
    at = scan.get("updated_at")
    if looking and at and datetime.now(timezone.utc) - (at if at.tzinfo else at.replace(tzinfo=timezone.utc)) > _STUCK:
        looking = False
    return {"emails": store.list(org, opportunity_id, email), "looking": looking,
            "looked_at": None if looking else scan.get("updated_at"),
            "note": None if looking else scan.get("note")}


@router.get("")
def bid_emails(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    email = _me(current_user)
    out = _view(org, opportunity_id, email)
    # Only asked when there is nothing to show: it is a call to another service.
    out["connected"] = True if out["emails"] or out["looked_at"] else _connected(email)
    return out


@router.post("/find")
def find_emails(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Look through the person's own mailbox for this bid's mail. Runs in the background."""
    org = _scope(opportunity_id, current_user)
    email = _me(current_user)
    if not _connected(email):
        raise HTTPException(status_code=400, detail="Connect your Outlook first, then look again.")
    if get_bid_mail_store().scan_claim(email, opportunity_id, datetime.now(timezone.utc) - _STUCK):
        from tasks.bid_mail_tasks import find_bid_mail_task

        find_bid_mail_task.delay(email, org, opportunity_id)
    return {**_view(org, opportunity_id, email), "connected": True}


class Which(BaseModel):
    # In the body, not the path: an Outlook message id is long and can hold "/" and "+".
    message_id: str


@router.post("/remove")
def remove_email(opportunity_id: str, body: Which, current_user: dict = Depends(get_current_user)) -> dict:
    """Takes the mail off this bid. The mail itself is untouched."""
    org = _scope(opportunity_id, current_user)
    if not get_bid_mail_store().remove(org, opportunity_id, _me(current_user), body.message_id):
        raise HTTPException(status_code=404, detail="That email isn't on this bid.")
    return {"removed": True}


@router.post("/keep")
def keep_email(opportunity_id: str, body: Which, current_user: dict = Depends(get_current_user)) -> dict:
    """The person confirms a guessed mail belongs to this bid."""
    org = _scope(opportunity_id, current_user)
    if not get_bid_mail_store().keep(org, opportunity_id, _me(current_user), body.message_id):
        raise HTTPException(status_code=404, detail="That email isn't on this bid.")
    return {"kept": True}
