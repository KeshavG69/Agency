"""Organization member management (admin).

The team-roster side of the auth layer: an admin lists members, promotes/demotes
roles, and removes people. Mirrors PriceIQ's organizations.py patterns
(require_admin + can_manage_user) but trimmed to what Collecct needs — no rate
presets / proposals. A last-admin guard makes it impossible to orphan an org.
"""
import logging
from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from auth.database import get_mongodb_client
from auth.crud import get_user_crud
from auth.dependencies import get_current_user, require_admin
from auth.rbac import can_manage_user
from utils.helpers import serialize_doc, serialize_docs
from utils.organizations import get_organization_crud

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


def _count_active_admins(org_id: ObjectId) -> int:
    """How many active admins this org currently has (for the last-admin guard)."""
    users = get_mongodb_client().get_users_collection()
    return users.count_documents({
        "organizations": {"$elemMatch": {
            "organization_id": org_id, "status": "active", "role": "admin",
        }}
    })


def _find_target(user_id: str) -> dict | None:
    """Resolve a target user by id, tolerating ObjectId or string-UUID _id."""
    user_crud = get_user_crud()
    try:
        return user_crud.collection.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return user_crud.collection.find_one({"$or": [{"_id": user_id}, {"id": user_id}]})


def _membership(target: dict, org_id: ObjectId) -> dict | None:
    return next(
        (o for o in target.get("organizations", []) if o["organization_id"] == org_id),
        None,
    )


class CadenceSettings(BaseModel):
    """How often this firm expects to be in front of a contact.

    Exposed because the right rhythm differs by firm AND by the mail history an org actually
    has: with only two months of correspondence ingested, nobody can be 90 days overdue, so a
    fixed default makes the relationship engine look broken. Admin-only, like every other org
    setting. All values are days / message counts and must be positive.
    """

    warm_threshold: int | None = None      # emails exchanged to count as "warm"
    warm_days: int | None = None           # expected rhythm for a warm contact
    developing_threshold: int | None = None
    developing_days: int | None = None
    lapsed_after_days: int | None = None   # past this, treat as lapsed, not "going cold"


class SamFeedSettings(BaseModel):
    """Which SAM.gov notices the daily radar brings in. `agencies` empty = every agency."""

    enabled: bool | None = None
    agencies: list[str] | None = None


class UpcomingWeeklySettings(BaseModel):
    """The Monday scan for contracts about to end. Off until an admin turns it on."""

    enabled: bool | None = None


def _clean_list(raw: str | list[str]) -> list[str]:
    """Comma-separated string or list -> trimmed, de-duped (case-insensitive), order kept."""
    items = raw.split(",") if isinstance(raw, str) else raw
    seen: dict[str, None] = {}
    for k in items:
        k = str(k).strip()
        if k and k.lower() not in {s.lower() for s in seen}:
            seen[k] = None
    return list(seen)


class OrgUpdateRequest(BaseModel):
    name: str | None = None
    uei: str | None = None  # SAM.gov Unique Entity ID (govcon identifier)
    # Capability focus areas ("DevSecOps, AI engineering, zero trust"). Entered comma-
    # separated by an admin and stored as a list. These do NOT filter ingestion — they are
    # given to the agents as the second half of the fit lens, so a matching opportunity is
    # ranked HIGHER rather than a non-matching one being dropped.
    keywords: str | list[str] | None = None
    relationship_cadence: CadenceSettings | None = None
    # The contract vehicles this firm holds (GSA MAS, OASIS+ …) — picked from on a manual upload.
    contract_vehicles: str | list[str] | None = None
    sam_feed: SamFeedSettings | None = None
    # The Monday scan for contracts about to end (tasks/upcoming_tasks.py). Off by default.
    upcoming_weekly: UpcomingWeeklySettings | None = None
    # "capture" = the full DoD-style pursuit (call the customer, capture docs); "gsa_quote" =
    # the short RFQ turnaround: review, decide, check requirements, price, write, submit.
    task_flow: str | None = None
    # Emails that may download the final files, besides every admin.
    download_allowed: str | list[str] | None = None
    # Emails that may see a bid's pricing, besides every admin (utils/pricing_view.py).
    pricing_allowed: str | list[str] | None = None
    # How the company writes, in its own words; wins over the learned voice (agent/voice_profile.py).
    voice_notes: str | None = None
    # What the company actually does, in a few sentences: the text every agent weighs fit against
    # (agent/company_profile.py). Written from the company's website when the UEI is looked up;
    # an admin's own wording is kept from then on.
    description: str | None = None


def _with_workflow(org: dict) -> dict:
    """The org document plus its workflow settings RESOLVED (defaults filled in), so the UI
    never has to know what an unset setting means."""
    from utils.org_settings import SUGGESTED_VEHICLES, org_settings

    org_id = str(org["_id"])  # read first: serialize_doc rewrites `_id` in place
    out = serialize_doc(org)
    # Every member reads this. A connection's stored key, sealed or not, is never theirs to have.
    for conn in (out.get("integrations") or {}).values():
        if isinstance(conn, dict):
            conn.pop("key", None)
    out["workflow"] = {**org_settings(org_id), "suggested_vehicles": list(SUGGESTED_VEHICLES)}
    return out


@router.get("/me")
def get_my_organization(current_user: dict = Depends(get_current_user)):
    """Current user's organization details."""
    org = get_organization_crud().get_by_id(current_user["organization_id"])
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return _with_workflow(_current_registration(org))


def _current_registration(org: dict) -> dict:
    """Show the registration the agents are reading, not the copy saved when the UEI was looked
    up: after the company renews on SAM.gov the two differed, and Settings gave one expiry date
    while the proposals gave another (2027-01-01). Only the cache is read here, never SAM.gov."""
    from utils.sam_gov import entity_peek

    fresh = entity_peek(org.get("uei") or "")
    if fresh and fresh != org.get("company_details"):
        try:
            get_mongodb_client().get_database().organizations.update_one(
                {"_id": org["_id"]}, {"$set": {"company_details": fresh}})
        except Exception as exc:  # noqa: BLE001 — showing it matters more than saving it
            logger.warning("Couldn't save the refreshed registration: %s", exc)
        org = {**org, "company_details": fresh}
    return org


@router.patch("/me")
def update_organization(body: OrgUpdateRequest, current_user: dict = Depends(require_admin)):
    """Update the organization's name and/or UEI (admin only)."""
    updates: dict = {}
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name cannot be empty")
        updates["name"] = name
    if body.uei is not None:
        updates["uei"] = body.uei.strip().upper()
    if body.keywords is not None:
        # Accept the raw comma-separated string the form sends, or an already-split list.
        updates["keywords"] = _clean_list(body.keywords)
    if body.contract_vehicles is not None:
        updates["settings.contract_vehicles"] = _clean_list(body.contract_vehicles)
    if body.download_allowed is not None:
        updates["settings.download_allowed"] = _clean_list(body.download_allowed)
    if body.pricing_allowed is not None:
        updates["settings.pricing_allowed"] = _clean_list(body.pricing_allowed)
    if body.voice_notes is not None:
        if len(body.voice_notes) > 4000:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Keep the notes under 4,000 characters.")
        updates["settings.voice_notes"] = body.voice_notes.strip()
    if body.description is not None:
        text = body.description.strip()
        if len(text) > 2000:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Keep the description under 2,000 characters.")
        org_now = get_organization_crud().get_by_id(current_user["organization_id"]) or {}
        stored = ((org_now.get("company_profile") or {}).get("description") or "").strip()
        if text != stored:  # the form sends it on every save: only a real change is an edit
            if text:
                # The admin's own words: no longer the website's, so its source link goes, and
                # a later UEI lookup will not write over it.
                updates["company_profile"] = {
                    **(org_now.get("company_profile") or {}),
                    "description": text, "source_url": "", "generated": False,
                    "edited_by": current_user.get("email") or str(current_user.get("_id")),
                }
            else:
                updates["company_profile"] = {}  # cleared: the next UEI lookup writes a fresh one
    if body.sam_feed is not None:
        if body.sam_feed.enabled is not None:
            updates["settings.sam_feed.enabled"] = body.sam_feed.enabled
        if body.sam_feed.agencies is not None:
            updates["settings.sam_feed.agencies"] = _clean_list(body.sam_feed.agencies)
    if body.upcoming_weekly is not None and body.upcoming_weekly.enabled is not None:
        updates["settings.upcoming_weekly.enabled"] = body.upcoming_weekly.enabled
    if body.task_flow is not None:
        from utils.org_settings import TASK_FLOWS

        if body.task_flow not in TASK_FLOWS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"task_flow must be one of {', '.join(TASK_FLOWS)}")
        updates["settings.task_flow"] = body.task_flow
    if body.relationship_cadence is not None:
        from utils.cadence import CADENCE_SETTING_KEYS

        given = body.relationship_cadence.model_dump(exclude_none=True)
        bad = [k for k, v in given.items() if int(v) <= 0]
        if bad:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cadence values must be positive: {', '.join(sorted(bad))}",
            )
        # Merge onto whatever is stored so setting one field does not clear the others.
        org_now = get_organization_crud().get_by_id(current_user["organization_id"]) or {}
        current = ((org_now.get("settings") or {}).get("relationship_cadence") or {})
        merged = {**current, **{k: int(v) for k, v in given.items() if k in CADENCE_SETTING_KEYS}}
        updates["settings.relationship_cadence"] = merged

    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nothing to update")
    updates["updated_at"] = datetime.utcnow()
    db = get_mongodb_client().get_database()
    db["organizations"].update_one({"_id": current_user["organization_id"]}, {"$set": updates})
    # Changing the UEI invalidates the cached SAM.gov profile the agents read.
    if "uei" in updates:
        from utils.sam_gov import invalidate_entity
        invalidate_entity(updates["uei"])
    # A new task flow changes which steps every pursuit owes — rebuild the plan now.
    if "settings.task_flow" in updates:
        from tasks.action_plan_tasks import plan_org_actions
        plan_org_actions.delay(str(current_user["organization_id"]))
    return _with_workflow(get_organization_crud().get_by_id(current_user["organization_id"]))


def _voice_out(org_id: str) -> dict:
    from agent.voice_profile import MIN_SAMPLES, stored_voice

    got = stored_voice(org_id)
    v = got.get("voice") or {}
    return {"profile": v.get("profile"), "samples": v.get("samples") or [],
            "built_at": v.get("built_at").isoformat() if v.get("built_at") else None,
            "notes": got.get("notes") or "", "min_samples": MIN_SAMPLES}


@router.get("/me/voice")
def get_voice(current_user: dict = Depends(get_current_user)):
    """How the company writes, as learned from its own documents, plus the admin's notes."""
    return _voice_out(str(current_user["organization_id"]))


@router.post("/me/voice/rebuild")
def rebuild_voice(current_user: dict = Depends(require_admin)):
    """Learn the voice again from the company's documents now (admin). Takes ~30 seconds."""
    from agent.voice_profile import build_voice_profile

    org = str(current_user["organization_id"])
    try:
        built = build_voice_profile(org)
    except Exception:  # noqa: BLE001
        logger.exception("Voice rebuild failed for %s", org)
        raise HTTPException(status_code=502, detail="Couldn't learn your voice just now. Try again in a minute.")
    if not built:
        raise HTTPException(status_code=400, detail="Add at least two proposals or technical write-ups your "
                                                    "company wrote to the Library first.")
    return _voice_out(org)


@router.post("/me/uei-lookup")
def lookup_organization_uei(current_user: dict = Depends(require_admin)):
    """Fetch the org's SAM.gov entity details from its stored UEI and save them (admin only)."""
    org = get_organization_crud().get_by_id(current_user["organization_id"])
    uei = (org or {}).get("uei")
    if not uei:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Set the UEI first, then look it up.")
    # This is the Save/refresh path — bust the Redis cache so we pull FRESH from
    # SAM.gov and re-cache it forever. Agents then read the (now fresh) cache.
    from utils.sam_gov import entity_cached, invalidate_entity
    invalidate_entity(uei)
    try:
        details = entity_cached(uei)
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if not details:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"No SAM.gov entity found for UEI {uei}.")
    # WHAT THE COMPANY ACTUALLY DOES — the other half of the fit lens.
    #
    # SAM.gov tells us what the org is ELIGIBLE for (NAICS, set-asides) and nothing about
    # what they are good at. That gap is not academic: with NAICS alone the Analyst read
    # Nexagen's registered manufacturing codes and recommended bidding on antenna and switch
    # parts — for a systems-engineering services company. SAM.gov hands us their own website
    # in `entity_url`, so we research it and store the answer for every agent to read.
    #
    # Best-effort and non-fatal: the UEI lookup is the user's action and must succeed even if
    # research does not. Runs on ORG_PROFILE_MODEL (small — this fires once per org).
    profile = None
    site = (details.get("entity_url") or "").strip()
    if site:
        try:
            from urllib.parse import urlparse

            from agent.company_research_agent import research_company
            from app.settings import settings as _s

            host = urlparse(site if "//" in site else f"http://{site}").netloc.lower()
            host = host[4:] if host.startswith("www.") else host
            if host:
                r = research_company(host, budget=3, model=_s.ORG_PROFILE_MODEL)
                if r.found:
                    # `source_url` is kept so a human can check where this came from — the
                    # narrative is machine-written and admin-editable, never asserted blind.
                    profile = {"industry": r.industry, "description": r.description,
                               "source_url": r.source_url, "generated": True}
        except Exception as exc:  # noqa: BLE001
            logger.warning("Org company-profile research failed for %s: %s", site, exc)

    db = get_mongodb_client().get_database()
    update: dict = {"company_details": details, "updated_at": datetime.utcnow()}
    if profile:
        # Never clobber a narrative an admin has edited by hand.
        if not ((org.get("company_profile") or {}).get("edited_by")):
            update["company_profile"] = profile
    db["organizations"].update_one({"_id": org["_id"]}, {"$set": update})
    return details


@router.get("/me/members")
def get_organization_members(current_user: dict = Depends(require_admin)):
    """List all members of the organization (admin only)."""
    members = get_organization_crud().get_members(current_user["organization_id"])
    for member in members:
        member.pop("password", None)
        member.pop("google_profile", None)
        member.pop("blacklisted_tokens", None)
    return serialize_docs(members)


@router.get("/me/stats")
def get_organization_stats(current_user: dict = Depends(require_admin)):
    """Member + pending-invitation counts (admin only)."""
    db = get_mongodb_client().get_database()
    org_id = current_user["organization_id"]
    active_members = db["users"].count_documents({
        "organizations": {"$elemMatch": {"organization_id": org_id, "status": "active"}}
    })
    pending_invitations = db["invitations"].count_documents({
        "organization_id": org_id, "status": "pending",
    })
    return {
        "active_members": active_members,
        "active_admins": _count_active_admins(org_id),
        "pending_invitations": pending_invitations,
    }


@router.post("/members/{user_id}/promote")
def promote_member_to_admin(user_id: str, current_user: dict = Depends(require_admin)):
    """Promote an active member to admin (admin only)."""
    target = _find_target(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    org_id = current_user["organization_id"]
    membership = _membership(target, org_id)
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="User is not a member of your organization")
    if membership["status"] != "active":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is not an active member")
    if membership["role"] == "admin":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is already an admin")

    get_user_crud().collection.update_one(
        {"_id": target["_id"], "organizations.organization_id": org_id},
        {"$set": {"organizations.$.role": "admin", "updatedAt": datetime.utcnow()}},
    )
    return {"success": True, "user_id": user_id, "new_role": "admin"}


@router.post("/members/{user_id}/demote")
def demote_member_to_user(user_id: str, current_user: dict = Depends(require_admin)):
    """Demote an admin back to a regular member (admin only).

    Blocked if the target is the org's only remaining admin (would orphan the org),
    and you cannot demote yourself.
    """
    current_user_id = str(current_user.get("_id"))
    if current_user_id == user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot demote yourself")

    target = _find_target(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    org_id = current_user["organization_id"]
    membership = _membership(target, org_id)
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="User is not a member of your organization")
    if membership["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is not an admin")
    if _count_active_admins(org_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cannot demote the last admin of the organization")

    get_user_crud().collection.update_one(
        {"_id": target["_id"], "organizations.organization_id": org_id},
        {"$set": {"organizations.$.role": "user", "updatedAt": datetime.utcnow()}},
    )
    return {"success": True, "user_id": user_id, "new_role": "user"}


@router.delete("/members/{user_id}")
def remove_organization_member(user_id: str, current_user: dict = Depends(require_admin)):
    """Remove a member from the organization (admin only, soft delete).

    Cannot remove yourself, someone outside your org, or the last remaining admin.
    """
    current_user_id = str(current_user.get("_id"))
    if current_user_id == user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cannot remove yourself from the organization")

    target = _find_target(user_id)
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    org_id = current_user["organization_id"]
    membership = _membership(target, org_id)
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="User does not belong to your organization")
    if not can_manage_user(target, current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You do not have permission to remove this user")
    if membership.get("role") == "admin" and _count_active_admins(org_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cannot remove the last admin of the organization")

    get_user_crud().collection.update_one(
        {"_id": target["_id"], "organizations.organization_id": org_id},
        {"$set": {"organizations.$.status": "removed", "updatedAt": datetime.utcnow()}},
    )
    return {"message": "User removed successfully from organization", "user_id": user_id}
