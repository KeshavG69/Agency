"""A bid's subcontractors: the companies teaming with us, each with its own folder in the bid's
storage for the teaming agreement and whatever else they send."""
import logging
import re
from typing import Optional

import asyncio
import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from auth.dependencies import get_current_user
from client.subcontractor_store import AGREEMENTS, get_subcontractor_store
from routers.requirements import _scope

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/opportunities/{opportunity_id}/subcontractors", tags=["subcontractors"])

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NO_STORAGE = "Connect SharePoint or Google Drive on the Library page to give this subcontractor a folder."
_NO_FOLDER = "Couldn't make this subcontractor's folder just now. Try again in a minute."


class Role(BaseModel):
    title: str = Field(max_length=120)
    people: int = Field(default=1, ge=1, le=500)


class SubIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    work: Optional[str] = Field(default=None, max_length=2000)
    contact_name: Optional[str] = Field(default=None, max_length=120)
    contact_email: Optional[str] = Field(default=None, max_length=200)
    roles: Optional[list[Role]] = Field(default=None, max_length=40)
    agreement: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=4000)
    # Their SAM.gov Unique Entity ID, when the person knows it or picks it from the matches.
    uei: Optional[str] = Field(default=None, max_length=20)


_UEI = re.compile(r"^[A-Z0-9]{12}$")
_MAX_FILE = 25 * 1024 * 1024
_RESEARCH_STUCK = timedelta(minutes=15)


def start_research(organization_id: str, opportunity_id: str, sub_id: str) -> bool:
    """Queue a look-up of the company and a read of its files, unless one is already running."""
    store = get_subcontractor_store()
    if not store.claim_research(organization_id, opportunity_id, sub_id, datetime.now(timezone.utc) - _RESEARCH_STUCK):
        return False
    from tasks.subcontractor_tasks import research_subcontractor_task

    try:
        research_subcontractor_task.delay(organization_id, opportunity_id, sub_id)
    except Exception:  # noqa: BLE001
        logger.exception("Subcontractor %s: couldn't queue its research", sub_id)
        store.edit(organization_id, opportunity_id, sub_id,
                   {"research": "failed", "research_note": "Couldn't start the research just now. Try again in a minute."})
        return False
    return True


def _clean(body: SubIn, existing: list[dict], own_id: str | None = None) -> dict:
    """The fields a person sent, tidied; raises the sentence to show them when one is wrong."""
    out: dict = {}
    sent = body.model_dump(exclude_unset=True)
    if "name" in sent:
        name = re.sub(r"\s+", " ", sent["name"] or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="Give the subcontractor a name.")
        if any(s["id"] != own_id and (s.get("name") or "").lower() == name.lower() for s in existing):
            raise HTTPException(status_code=409, detail=f"{name} is already on this bid.")
        out["name"] = name
    for key in ("work", "contact_name", "notes"):
        if key in sent:
            out[key] = (sent[key] or "").strip()
    if "contact_email" in sent:
        email = (sent["contact_email"] or "").strip().lower()
        if email and not _EMAIL.match(email):
            raise HTTPException(status_code=400, detail="That contact email doesn't look right.")
        out["contact_email"] = email
    if "roles" in sent:
        out["roles"] = [{"title": r.title.strip(), "people": r.people} for r in body.roles or [] if r.title.strip()]
    if "uei" in sent:
        uei = re.sub(r"\s+", "", sent["uei"] or "").upper()
        if uei and not _UEI.match(uei):
            raise HTTPException(status_code=400, detail="A UEI is 12 letters and numbers. Check it and try again.")
        out["uei"] = uei
    if "agreement" in sent:
        if sent["agreement"] not in AGREEMENTS:
            raise HTTPException(status_code=400, detail="Pick where the teaming agreement stands.")
        out["agreement"] = sent["agreement"]
    return out


def make_folder(organization_id: str, opportunity_id: str, sub_id: str) -> None:
    """Give the subcontractor its folder. Storage can be slow or disconnected, so this runs after
    the answer has gone back, and what went wrong is kept on the row as a sentence."""
    from utils.bid_files import NoSharePoint, subcontractor_folder

    store = get_subcontractor_store()
    sub = store.get(organization_id, opportunity_id, sub_id)
    if not sub or (sub.get("folder") or {}).get("id"):
        return
    try:
        folder = subcontractor_folder(organization_id, opportunity_id, sub["name"])
        store.edit(organization_id, opportunity_id, sub_id, {"folder": folder, "folder_note": None})
    except NoSharePoint:
        logger.info("Subcontractor %s: no storage to make a folder in", sub_id)
        store.edit(organization_id, opportunity_id, sub_id, {"folder_note": _NO_STORAGE})
    except Exception:  # noqa: BLE001
        logger.exception("Subcontractor %s: couldn't make its folder", sub_id)
        store.edit(organization_id, opportunity_id, sub_id, {"folder_note": _NO_FOLDER})


def _found(row: dict | None) -> dict:
    if row is None:
        raise HTTPException(status_code=404, detail="Subcontractor not found")
    return row


@router.get("")
def list_subcontractors(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    return {"subcontractors": get_subcontractor_store().list(org, opportunity_id)}


@router.post("")
def add_subcontractor(opportunity_id: str, body: SubIn, background: BackgroundTasks,
                      current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    store = get_subcontractor_store()
    if body.name is None:
        raise HTTPException(status_code=400, detail="Give the subcontractor a name.")
    fields = {"work": "", "contact_name": "", "contact_email": "", "roles": [], "notes": "",
              **_clean(body, store.list(org, opportunity_id))}
    by = (current_user.get("email") or "").lower() or None
    row = store.add(org, opportunity_id, fields, by)
    from client.crm_store import get_crm_store

    get_crm_store().set_team_solo(opportunity_id, org, False, by)  # an earlier "just us" no longer holds
    background.add_task(make_folder, org, opportunity_id, row["id"])
    start_research(org, opportunity_id, row["id"])  # who they are, from SAM.gov: free, and asked for by nobody
    return _found(store.get(org, opportunity_id, row["id"]))


class TeamAnswer(BaseModel):
    solo: bool


@router.post("/answer")
def answer_team(opportunity_id: str, body: TeamAnswer, current_user: dict = Depends(get_current_user)) -> dict:
    """The person says whether the company is bidding alone. Asked once, before anything is
    written, so nobody finds out about subcontractors after the documents exist."""
    org = _scope(opportunity_id, current_user)
    from client.crm_store import get_crm_store

    get_crm_store().set_team_solo(opportunity_id, org, body.solo, (current_user.get("email") or "").lower() or None)
    return {"solo": body.solo}


@router.patch("/{sub_id}")
def edit_subcontractor(opportunity_id: str, sub_id: str, body: SubIn,
                       current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    store = get_subcontractor_store()
    _found(store.get(org, opportunity_id, sub_id))
    before = _found(store.get(org, opportunity_id, sub_id))
    fields = _clean(body, store.list(org, opportunity_id), sub_id)
    row = _found(store.edit(org, opportunity_id, sub_id, fields) if fields else before)
    # A different company, or a different registration, is a different thing to look up.
    if any(k in fields and fields[k] != before.get(k) for k in ("name", "uei")):
        start_research(org, opportunity_id, sub_id)
        row = _found(store.get(org, opportunity_id, sub_id))
    return row


@router.delete("/{sub_id}")
def remove_subcontractor(opportunity_id: str, sub_id: str,
                         current_user: dict = Depends(get_current_user)) -> dict:
    """Takes the company off the bid. Its folder stays in storage with everything in it."""
    org = _scope(opportunity_id, current_user)
    if not get_subcontractor_store().remove(org, opportunity_id, sub_id):
        raise HTTPException(status_code=404, detail="Subcontractor not found")
    get_subcontractor_store().remove_docs(org, opportunity_id, sub_id)  # what was read; the files stay in storage
    return {"removed": True}


@router.post("/{sub_id}/research")
def research(opportunity_id: str, sub_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Look the company up again and read its files again."""
    org = _scope(opportunity_id, current_user)
    store = get_subcontractor_store()
    _found(store.get(org, opportunity_id, sub_id))
    start_research(org, opportunity_id, sub_id)
    return _found(store.get(org, opportunity_id, sub_id))


@router.get("/{sub_id}/documents")
def uploaded_documents(opportunity_id: str, sub_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    _found(get_subcontractor_store().get(org, opportunity_id, sub_id))
    return {"documents": get_subcontractor_store().list_docs(org, opportunity_id, sub_id)}


@router.post("/{sub_id}/documents")
async def upload_documents(opportunity_id: str, sub_id: str, files: list[UploadFile] = File(...),
                           current_user: dict = Depends(get_current_user)) -> dict:
    """Put the subcontractor's own documents (capability statement, past performance, resumes) in
    its folder in the company's storage, then read them. The person never opens the storage."""
    org = _scope(opportunity_id, current_user)
    store = get_subcontractor_store()
    sub = _found(store.get(org, opportunity_id, sub_id))
    if len(files) > 20:
        raise HTTPException(status_code=400, detail="Upload up to 20 files at a time.")
    if not (sub.get("folder") or {}).get("id"):
        await asyncio.to_thread(make_folder, org, opportunity_id, sub_id)
        sub = _found(store.get(org, opportunity_id, sub_id))
    folder = sub.get("folder") or {}
    if not folder.get("id"):
        raise HTTPException(status_code=409, detail=sub.get("folder_note") or _NO_STORAGE)
    from client.crm_store import get_crm_store
    from utils import file_store

    bid = (get_crm_store().get_opportunity(opportunity_id, org) or {}).get("sharepoint_folder") or {}
    pointer = {"drive_id": bid.get("drive_id"), "subfolders": {"here": folder}}
    by = (current_user.get("email") or "").lower() or None
    saved, refused = [], []
    for f in files:
        name = os.path.basename(f.filename or "document")
        data = await f.read()
        if not data:
            refused.append(f"{name} is empty.")
            continue
        if len(data) > _MAX_FILE:
            refused.append(f"{name} is over 25 MB.")
            continue
        try:
            put = await asyncio.to_thread(file_store.file_to_bid_subfolder, org, pointer, "here", name, data)
        except Exception:  # noqa: BLE001
            logger.exception("Subcontractor %s: couldn't save %s", sub_id, name)
            put = None
        if not put or not put.get("sharepoint_item_id"):
            refused.append(f"{name} couldn't be saved to your file storage.")
            continue
        store.add_doc(org, opportunity_id, sub_id, {
            "item_id": put["sharepoint_item_id"], "drive_id": bid.get("drive_id"), "name": name,
            "size": len(data), "url": put.get("sharepoint_url"), "uploaded_by": by})
        saved.append(name)
    if saved:
        start_research(org, opportunity_id, sub_id)
    return {"saved": saved, "refused": refused, "subcontractor": store.get(org, opportunity_id, sub_id),
            "documents": store.list_docs(org, opportunity_id, sub_id)}


@router.post("/{sub_id}/folder")
def retry_folder(opportunity_id: str, sub_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    store = get_subcontractor_store()
    _found(store.get(org, opportunity_id, sub_id))
    make_folder(org, opportunity_id, sub_id)
    return _found(store.get(org, opportunity_id, sub_id))


@router.get("/{sub_id}/files")
def subcontractor_files(opportunity_id: str, sub_id: str,
                        current_user: dict = Depends(get_current_user)) -> dict:
    """What is in the subcontractor's folder right now, read live from storage."""
    org = _scope(opportunity_id, current_user)
    sub = _found(get_subcontractor_store().get(org, opportunity_id, sub_id))
    folder = sub.get("folder") or {}
    if not folder.get("id"):
        return {"folder": None, "files": [], "note": sub.get("folder_note")}
    from client.crm_store import get_crm_store
    from utils.file_store import list_bid_documents

    bid = (get_crm_store().get_opportunity(opportunity_id, org) or {}).get("sharepoint_folder") or {}
    try:
        files = list_bid_documents(org, {"drive_id": bid.get("drive_id"),
                                         "subfolders": {sub["name"]: folder}})
    except Exception:  # noqa: BLE001
        logger.exception("Subcontractor %s: couldn't list its folder", sub_id)
        return {"folder": folder, "files": [], "note": "Couldn't read this folder just now."}
    return {"folder": folder, "files": files, "note": None}
