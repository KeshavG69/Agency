"""Who sees a bid's pricing, and what everyone else is given instead.

Pricing is the one part of a bid a company keeps to a few people. Every admin sees it, plus the
people an admin names (Organisation settings). Anyone else still sees that the bid has a price
line, whether it is priced, and the total; never the rate build-up: no price per period, no
position count, no link into PriceIQ, and no price file to open, download or have attached.

This is applied on the server, to everything Collecct itself hands out. A file sitting in the
company's SharePoint or Google Drive is governed there: someone with the folder open in that
storage sees what its own permissions let them see.
"""
from __future__ import annotations

import functools
import inspect

from fastapi import HTTPException

# What a person without pricing access may still know about a price line.
_OPEN = ("status", "total", "priced_at", "stage", "started_at", "error", "placing_at")
NO_ACCESS = "Pricing on this bid is limited to the people named in Organisation settings."


def can_see_pricing(user: dict) -> bool:
    if user.get("role") == "admin":
        return True
    from utils.org_settings import org_settings

    allowed = org_settings(str(user["organization_id"]))["pricing_allowed"]
    return (user.get("email") or "").lower() in {e.lower() for e in allowed}


def need_pricing(user: dict) -> None:
    if not can_see_pricing(user):
        raise HTTPException(status_code=403, detail=NO_ACCESS)


def is_price_line(item: dict) -> bool:
    return item.get("production") == "price" or item.get("kind") == "pricing"


def hide_in_row(row):
    """A checklist as someone without pricing access gets it. Anything else is returned as is."""
    if not isinstance(row, dict) or not isinstance(row.get("items"), list):
        return row
    items = []
    for item in row["items"]:
        if isinstance(item, dict) and is_price_line(item):
            item = {**item, "files": [], "pricing_hidden": True}
            if isinstance(item.get("pricing"), dict):
                item["pricing"] = {k: v for k, v in item["pricing"].items() if k in _OPEN}
        items.append(item)
    return {**row, "items": items}


def guarded(handler):
    """For a route that returns a checklist: hide the pricing from a caller who may not see it.
    The route keeps its own name and arguments, so FastAPI reads it exactly as before."""
    if inspect.iscoroutinefunction(handler):
        @functools.wraps(handler)
        async def run(*args, **kwargs):
            out = await handler(*args, **kwargs)
            return out if can_see_pricing(kwargs["current_user"]) else hide_in_row(out)
    else:
        @functools.wraps(handler)
        def run(*args, **kwargs):
            out = handler(*args, **kwargs)
            return out if can_see_pricing(kwargs["current_user"]) else hide_in_row(out)
    return run


def price_documents(organization_id: str, opportunity_id: str | None = None) -> tuple[set[str], set[str]]:
    """(document ids, storage file ids) of every price file: PriceIQ's workbooks and whatever a
    person uploaded to a price line. For one bid, or for the whole company."""
    from bson import ObjectId

    from client.crm_store import get_crm_store
    from client.requirements_store import get_requirements_store

    crm = get_crm_store()
    scope = {"organization_id": organization_id, **({"opportunity_id": opportunity_id} if opportunity_id else {})}
    doc_ids: set[str] = set()
    opp_ids: set[str] = set()
    for row in get_requirements_store().rows.find(scope, {"opportunity_id": 1, "items.production": 1,
                                                          "items.kind": 1, "items.files.id": 1}):
        opp_ids.add(row.get("opportunity_id"))
        for item in row.get("items") or []:
            if is_price_line(item):
                doc_ids |= {str(f["id"]) for f in item.get("files") or [] if f.get("id")}
    storage: set[str] = set()
    which = {"opportunity_id": opportunity_id} if opportunity_id else {"opportunity_id": {"$in": [i for i in opp_ids if i]}}
    oids = []
    for i in doc_ids:
        try:
            oids.append(ObjectId(i))
        except Exception:  # noqa: BLE001
            continue
    for doc in crm.documents.find({"$or": [{**which, "type": "pricing"}, {"_id": {"$in": oids}}]},
                                  {"sharepoint_item_id": 1}):
        doc_ids.add(str(doc["_id"]))
        if doc.get("sharepoint_item_id"):
            storage.add(doc["sharepoint_item_id"])
    return doc_ids, storage
