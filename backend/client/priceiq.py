"""PriceIQ: the pricing product an organisation connects with its own API key.

Collecct sends one solicitation file, PriceIQ works out the staffing and the price, and Collecct
reads back the numbers and the Excel workbook. The key is made in PriceIQ's settings, belongs to
ONE PriceIQ organisation, and is stored here encrypted (utils/secret_box.py) on the Collecct
organisation that pasted it. It is never sent to the browser and never logged.

Every failure raises PriceIQError with a plain sentence: those are shown to people.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import httpx
from bson import ObjectId

from app.settings import settings
from auth.database import get_mongodb_client
from utils.secret_box import seal, unseal

logger = logging.getLogger(__name__)

NOT_SET_UP = "PriceIQ isn't set up on this server yet."
NOT_CONNECTED = "Connect PriceIQ in Organisation settings first."
REJECTED = "PriceIQ didn't accept that key. Create a new one in PriceIQ's settings and paste it again."
UNREACHABLE = "PriceIQ didn't respond. Try again in a minute."


class PriceIQError(Exception):
    """Its text is a sentence a person can read."""


def _orgs():
    return get_mongodb_client().get_database()["organizations"]


def _oid(organization_id: str):
    try:
        return ObjectId(organization_id)
    except Exception:  # noqa: BLE001
        return organization_id


def connection(organization_id: str) -> dict:
    """What a screen may show about the connection. Never the key."""
    c = ((_orgs().find_one({"_id": _oid(organization_id)}, {"integrations.priceiq": 1}) or {})
         .get("integrations") or {}).get("priceiq") or {}
    if not c.get("key"):
        return {"connected": False, "available": bool(settings.PRICEIQ_API_URL)}
    if unseal(c["key"]) is None:
        # Saved under another server's secret (or the secret changed): it can't be opened here,
        # so it is not a connection. Say so, instead of "connected" followed by a refusal.
        return {"connected": False, "available": bool(settings.PRICEIQ_API_URL), "reconnect": True,
                "organization_name": c.get("organization_name")}
    return {"connected": True, "available": bool(settings.PRICEIQ_API_URL),
            "organization_name": c.get("organization_name"), "email": c.get("email"),
            "hint": c.get("hint"), "connected_by": c.get("connected_by"), "connected_at": c.get("connected_at")}


def _key(organization_id: str) -> str:
    c = ((_orgs().find_one({"_id": _oid(organization_id)}, {"integrations.priceiq.key": 1}) or {})
         .get("integrations") or {}).get("priceiq") or {}
    key = unseal(c["key"]) if c.get("key") else None
    if not key:
        raise PriceIQError(NOT_CONNECTED)
    return key


def _call(method: str, path: str, key: str, *, timeout: float = 60, passes: tuple[int, ...] = (),
          **kw) -> httpx.Response:
    """`passes`: error statuses handed back to the caller instead of raised."""
    if not settings.PRICEIQ_API_URL:
        raise PriceIQError(NOT_SET_UP)
    try:
        r = httpx.request(method, settings.PRICEIQ_API_URL.rstrip("/") + path,
                          headers={"Authorization": f"Bearer {key}"}, timeout=timeout, **kw)
    except httpx.HTTPError as exc:
        logger.warning("PriceIQ %s %s failed: %s", method, path, type(exc).__name__)
        raise PriceIQError(UNREACHABLE) from exc
    if r.status_code in passes:
        return r
    if r.status_code == 401:
        raise PriceIQError(REJECTED)
    if r.status_code == 402:
        raise PriceIQError("PriceIQ needs a payment method for this. Add a card in PriceIQ's billing settings, then try again.")
    if r.status_code == 429:
        raise PriceIQError("PriceIQ is busy with this account's earlier requests. Try again in a few minutes.")
    if r.status_code >= 400:
        logger.warning("PriceIQ %s %s -> %s %s", method, path, r.status_code, r.text[:300])
        raise PriceIQError("PriceIQ couldn't do that just now. Try again in a minute.")
    return r


def connect(organization_id: str, key: str, by_email: str) -> dict:
    """Check the key with PriceIQ, then keep it (encrypted) on this organisation."""
    key = (key or "").strip()
    if not key.startswith("piq_") or len(key) < 20:
        raise PriceIQError("That doesn't look like a PriceIQ key. Copy the whole key from PriceIQ's settings; it starts with piq_.")
    who = _call("GET", "/api/api-keys/whoami", key).json()
    _orgs().update_one({"_id": _oid(organization_id)}, {"$set": {"integrations.priceiq": {
        "key": seal(key), "hint": f"{key[:8]}…{key[-4:]}",
        "organization_name": who.get("organization_name"), "email": who.get("email"),
        "connected_by": by_email, "connected_at": datetime.now(timezone.utc),
    }}})
    return connection(organization_id)


def disconnect(organization_id: str) -> dict:
    _orgs().update_one({"_id": _oid(organization_id)}, {"$unset": {"integrations.priceiq": ""}})
    return connection(organization_id)


def quote(organization_id: str) -> dict:
    """What the next pricing will cost this organisation in PriceIQ, to confirm before starting."""
    b = _call("GET", "/api/billing/status", _key(organization_id)).json()
    free = bool(b.get("free_proposal_available"))
    cents = b.get("basic_price_cents")
    # The workbook comes with PriceIQ's advanced analysis, a second charge, so the cost of
    # pricing a bid here is both. (A PriceIQ that doesn't state an advanced price is an older
    # one whose workbook needs no advanced analysis: then the cost is the basic price alone.)
    more = b.get("advanced_price_cents")
    total = None if free or cents is None else round((cents + (more or 0)) / 100, 2)
    return {"free": free, "can_price": bool(b.get("can_create_proposals")),
            "has_payment_method": bool(b.get("has_payment_method")),
            "price_usd": total,
            "basic_usd": None if free or cents is None else round(cents / 100, 2),
            "advanced_usd": None if free or not more else round(more / 100, 2)}


def upload(organization_id: str, name: str, solicitation_number: Optional[str], filename: str, content: bytes) -> str:
    """Start pricing one solicitation. Returns PriceIQ's proposal id. NEVER retried by callers:
    a second upload is a second proposal, and a second charge."""
    r = _call("POST", "/api/proposals/upload", _key(organization_id), timeout=180,
              data={"name": name[:200], "solicitation_number": solicitation_number or "", "wage_source_type": "bls"},
              files=[("files", (filename, content, "application/octet-stream"))])
    pid = (r.json() or {}).get("proposal_id")
    if not pid:
        raise PriceIQError("PriceIQ didn't start pricing. Try again in a minute.")
    return str(pid)


def status(organization_id: str, proposal_id: str) -> dict:
    return _call("GET", f"/api/proposals/{proposal_id}/status", _key(organization_id)).json()


def summary(organization_id: str, proposal_id: str) -> dict:
    return _call("GET", f"/api/proposals/{proposal_id}/summary", _key(organization_id)).json()


ADVANCED_UNPAID = ("The price is in, but PriceIQ couldn't charge for the advanced analysis that the workbook "
                   "needs. Check the card in PriceIQ's billing settings. You can also open the proposal in "
                   "PriceIQ and run Advanced Analysis there.")


def advanced_result(organization_id: str, proposal_id: str, subcontractors: list[str] | None = None) -> dict:
    """Buy PriceIQ's advanced analysis for a priced proposal: the step that unlocks its workbook.
    PriceIQ charges once per proposal however often this is called, so a rerun is safe.

    `subcontractors` names the bid's subcontractors, so the workbook has a sheet for each. No hours
    are moved to them here: the price stays the prime's until a person assigns the work in PriceIQ.
    Returns {"ok", "subcontractors"}: `ok` is False when this PriceIQ has no such step (an older
    one, whose workbook needs none); `subcontractors` is the names PriceIQ now holds, or None when
    it did not say (none were sent, or it is a PriceIQ from before it took them)."""
    names = [n.strip() for n in subcontractors or [] if (n or "").strip()]
    kw = {"json": {"subcontractors": [{"name": n} for n in names]}} if names else {}
    r = _call("POST", f"/api/proposals/{proposal_id}/advanced", _key(organization_id), timeout=120,
              passes=(402, 403, 404, 405), **kw)
    if r.status_code == 402:
        raise PriceIQError(ADVANCED_UNPAID)
    held = None
    if names and r.status_code < 400:
        try:
            got = r.json().get("subcontractors")
            held = [str(x) for x in got] if isinstance(got, list) and got else None
        except Exception:  # noqa: BLE001
            held = None
    return {"ok": r.status_code < 400, "subcontractors": held}


def advanced(organization_id: str, proposal_id: str) -> bool:
    return advanced_result(organization_id, proposal_id)["ok"]


def workbook(organization_id: str, proposal_id: str) -> bytes:
    return _call("GET", f"/api/excel/generate-from-proposal/{proposal_id}", _key(organization_id), timeout=180).content


def review_url(proposal_id: str) -> Optional[str]:
    base = settings.PRICEIQ_APP_URL.rstrip("/")
    return f"{base}/proposals/{proposal_id}" if base else None
