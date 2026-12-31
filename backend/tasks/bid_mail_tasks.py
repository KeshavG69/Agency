"""Putting a person's mail on the bids it belongs to (utils/bid_mail_match.py says which).

Two ways in: a mail that has just arrived (the Outlook webhook), and a person asking a bid to
look through their mailbox for what is already there. Neither asks a model anything, and neither
sends, moves or changes a mail.
"""
from __future__ import annotations

import logging

from app.worker import celery_app
from client.bid_mail_store import get_bid_mail_store
from client.crm_store import get_crm_store
from client.subcontractor_store import get_subcontractor_store
from utils.bid_mail_match import FREE_MAIL, bid_people, domain, match, number_key, plain

logger = logging.getLogger(__name__)

_MAX_SEARCHES = 14  # one bid's look through a mailbox never makes more Outlook searches than this


def _bids(organization_id: str) -> tuple[list[dict], dict[str, list[dict]]]:
    subs_by_bid: dict[str, list[dict]] = {}
    for s in get_subcontractor_store().for_organization(organization_id):
        subs_by_bid.setdefault(s["opportunity_id"], []).append(s)
    return get_crm_store().bids_for_mail(organization_id, list(subs_by_bid)), subs_by_bid


def link_messages(organization_id: str, employee_email: str, messages: list[dict],
                  only: str | None = None) -> int:
    """Save each mail on the bids it belongs to; `only` keeps just one bid's. Returns how many
    rows are new."""
    store = get_bid_mail_store()
    bids, subs_by_bid = _bids(organization_id)
    if not bids or not messages:
        return 0
    threads = store.threads(employee_email, [m.get("conversation_id") for m in messages])
    new = 0
    for msg in messages:
        if not msg.get("message_id"):
            continue
        if not msg.get("snippet"):
            msg = {**msg, "snippet": plain(msg.get("body"), msg.get("body_is_html"))[:280]}
        for hit in match(msg, bids, subs_by_bid, domain(employee_email), threads):
            if only and hit["opportunity_id"] != only:
                continue
            new += store.add(organization_id, employee_email, hit["opportunity_id"], msg, hit["reason"],
                             hit["sure"], hit["subcontractor_id"])
    return new


@celery_app.task(bind=True, name="bid_mail.link_message", max_retries=2, default_retry_delay=20)
def link_outlook_message_task(self, employee_email: str, message_id: str) -> dict:
    """A mail has just arrived: put it on the bids it belongs to, or leave it alone."""
    from auth.crud import UserCRUD
    from utils.composio_utils import fetch_outlook_message

    user = UserCRUD.get_user_by_email(employee_email)
    if not user or not user.organization_id:
        return {"linked": 0, "reason": "no_organization"}
    try:
        msg = fetch_outlook_message(message_id, user_id=employee_email)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Bid mail: fetching %s for %s failed: %s", message_id, employee_email, type(exc).__name__)
        raise self.retry(exc=exc)
    return {"linked": link_messages(str(user.organization_id), employee_email.lower(), [msg])}


def searches(bid: dict, subs: list[dict], own_domain: str) -> list[str]:
    """What to ask Outlook's search for one bid: its number, each subcontractor's company, and each
    named person. A whole agency's domain is never searched: that is thousands of unrelated mails."""
    out: list[str] = []
    number = (bid.get("solicitation_number") or "").strip()
    if number_key(number):
        out.append(f'"{number}"')
    for s in subs:
        d = domain(s.get("contact_email"))
        if d and d not in FREE_MAIL and d != own_domain and f"participants:{d}" not in out:
            out.append(f"participants:{d}")
    for email in bid_people(bid, subs):
        if f"participants:{domain(email)}" not in out and f"participants:{email}" not in out:
            out.append(f"participants:{email}")
    return out[:_MAX_SEARCHES]


@celery_app.task(bind=True, name="bid_mail.find", max_retries=0)
def find_bid_mail_task(self, employee_email: str, organization_id: str, opportunity_id: str) -> dict:
    """Look through one person's mailbox for the mail that belongs to one bid."""
    from utils.composio_utils import search_messages

    store = get_bid_mail_store()
    employee_email = employee_email.lower()
    try:
        bids, subs_by_bid = _bids(organization_id)
        bid = next((b for b in bids if b["id"] == opportunity_id), None)
        if bid is None:  # not a bid we decided on, and no subcontractor on it
            opp = get_crm_store().get_opportunity(opportunity_id, organization_id)
            bid = opp and {k: opp.get(k) for k in ("id", "solicitation_number", "poc_email", "recommended_contacts")}
        asks = searches(bid, subs_by_bid.get(opportunity_id) or [], domain(employee_email)) if bid else []
        seen: dict[str, dict] = {}
        for q in asks:
            for m in search_messages(employee_email, q, limit=60):
                seen.setdefault(m["message_id"], m)
        new = link_messages(organization_id, employee_email, list(seen.values()), only=opportunity_id)
        note = None if asks else ("This bid has no solicitation number, contact or subcontractor to look for yet.")
        store.scan_set(employee_email, opportunity_id, {"status": "done", "found": new, "note": note})
        return {"opportunity_id": opportunity_id, "new": new, "searched": len(asks)}
    except Exception:  # noqa: BLE001
        logger.exception("Bid mail: looking through %s's mailbox for %s failed", employee_email, opportunity_id)
        store.scan_set(employee_email, opportunity_id,
                       {"status": "failed", "note": "Couldn't look through your mailbox just now. Try again in a minute."})
        return {"opportunity_id": opportunity_id, "status": "failed"}
