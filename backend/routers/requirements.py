"""The required-documents checklist for one opportunity."""
import asyncio
import io
import logging
import os
import re
import tempfile
import zipfile
from typing import get_args

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel

from auth.dependencies import get_current_user
from utils.pricing_view import can_see_pricing, guarded, is_price_line
from client.crm_store import get_crm_store
from client.requirements_store import get_requirements_store
from models.requirements import ItemKind

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/opportunities/{opportunity_id}/requirements", tags=["requirements"])

_KINDS = set(get_args(ItemKind))
_EDITABLE = {"title", "detail", "page_limit", "done", "note"}


def _scope(opportunity_id: str, user: dict) -> str:
    """The caller's org, after confirming this opportunity belongs to it."""
    org = str(user["organization_id"])
    if get_crm_store().get_opportunity(opportunity_id, org) is None:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return org


def _reader(user: dict) -> str | None:
    """Whose library access a writer uses: an admin's covers the whole org."""
    return None if user.get("role") == "admin" else (user.get("email") or "").lower()


def _need_download(user: dict) -> None:
    """The final files leave Collecct only through the people named for it: everyone else works
    on the online master."""
    from utils.org_settings import can_download

    if not can_download(user):
        raise HTTPException(status_code=403, detail="Only the people named in Organisation settings "
                                                    "can download the final files.")


def _found(row: dict | None) -> dict:
    if row is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    return row


@router.get("")
@guarded
def get_requirements(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    store = get_requirements_store()
    # The checklist polls this while a write runs, so a write that died gets noticed here.
    row = store.expire_stuck(org, opportunity_id, store.get(org, opportunity_id))
    return row or {"status": "none", "items": []}


@router.post("/read")
@guarded
def read_now(opportunity_id: str, only_if_new: bool = False,
             current_user: dict = Depends(get_current_user)) -> dict:
    """Read (or re-read, after an amendment) the solicitation's files. `only_if_new` is the Bid's
    first read, started by opening the tab: it must never restart one already there."""
    org = _scope(opportunity_id, current_user)
    from tasks.requirements_tasks import queue_read

    queue_read(opportunity_id, org, only_if_new=only_if_new)
    return {"status": "reading"}


@router.get("/access")
@guarded
def access(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """What this person can do with the bid's files, and where those files live."""
    org = _scope(opportunity_id, current_user)
    from utils.file_store import NAMES, provider
    from utils.org_settings import can_download

    opp = get_crm_store().get_opportunity(opportunity_id, org) or {}
    storage = provider(org)
    return {
        "can_download": can_download(current_user),
        "can_see_pricing": can_see_pricing(current_user),
        "sharepoint_connected": bool(storage),
        "storage_name": NAMES.get(storage),
        "folder_url": (opp.get("sharepoint_folder") or {}).get("web_url"),
    }


class ItemEdit(BaseModel):
    title: str | None = None
    detail: str | None = None
    page_limit: str | None = None
    done: bool | None = None
    note: str | None = None


@router.patch("/items/{item_id}")
@guarded
def edit_item(opportunity_id: str, item_id: str, body: ItemEdit,
              current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k in _EDITABLE}
    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")
    if fields.get("title") is not None and not fields["title"].strip():
        raise HTTPException(status_code=400, detail="An item needs a title")
    # A person's edit is the truth from here on, so an unconfirmed quote stops mattering.
    if set(fields) & {"title", "detail", "page_limit"}:
        fields["verified"] = True
    return _found(get_requirements_store().edit_item(org, opportunity_id, item_id, fields))


class ItemAdd(BaseModel):
    title: str
    kind: str = "other"
    detail: str = ""


@router.post("/items")
@guarded
def add_item(opportunity_id: str, body: ItemAdd, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="An item needs a title")
    kind = body.kind if body.kind in _KINDS else "other"
    return _found(get_requirements_store().add_item(org, opportunity_id, body.title.strip(), kind, body.detail.strip()))


@router.delete("/items/{item_id}")
@guarded
def remove_item(opportunity_id: str, item_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    org = _scope(opportunity_id, current_user)
    return _found(get_requirements_store().remove_item(org, opportunity_id, item_id))


@router.post("/items/{item_id}/file")
@guarded
async def attach_file(opportunity_id: str, item_id: str, file: UploadFile = File(...),
                      current_user: dict = Depends(get_current_user)) -> dict:
    """Attach the finished document to a checklist line. It goes in the bid's SharePoint folder
    like everything else, and also appears under the opportunity's documents."""
    org = _scope(opportunity_id, current_user)
    from tasks.proposal_tasks import free_name
    from utils import bid_files

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="That file is empty")
    store = get_requirements_store()
    row = _found(store.get(org, opportunity_id))
    item = next((i for i in row.get("items") or [] if i["id"] == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Requirement not found")
    name = free_name(row, item_id, os.path.basename(file.filename or "document"))
    try:
        saved = await asyncio.to_thread(bid_files.save, org, opportunity_id, name, data,
                                        bid_files.subfolder_for(item.get("title")))
    except bid_files.NoSharePoint as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    # The same name replaced the file in SharePoint, so it replaces the entry here too.
    files = item.get("files") or []
    same = next((f for f in files if f["title"] == name), None)
    doc_id = bid_files.record(opportunity_id, "checklist", "response", name, saved, same and same["id"])
    entry = {"id": doc_id, "title": name, "size": len(data), "edit_url": saved["edit_url"]}
    fields: dict = {"files": [*[f for f in files if f is not same], entry]}
    # For a signed form or a provided document, the upload IS the work, so the line is done. A
    # written document still needs a person to read it first.
    if item.get("production", "write") != "write":
        fields["done"] = True
    return _found(store.edit_item(org, opportunity_id, item_id, fields))


@router.post("/amendment")
@guarded
async def add_amendment(opportunity_id: str, files: list[UploadFile] = File(...),
                        current_user: dict = Depends(get_current_user)) -> dict:
    """Add an amendment: it joins the solicitation's files, goes in the Solicitation folder, and
    the requirements are read again with it. Ticks, notes and files on the list are kept."""
    org = _scope(opportunity_id, current_user)
    from routers.opportunities import _upload_one
    from tasks.requirements_tasks import queue_read
    from tasks.sharepoint_tasks import provision_bid_folders_task

    added = 0
    for f in files:
        data = await f.read()
        if not data:
            continue
        name = os.path.basename(f.filename or "amendment")
        with tempfile.NamedTemporaryFile(delete=True) as tmp:
            tmp.write(data)
            tmp.flush()
            url, key = await asyncio.to_thread(_upload_one, tmp.name, org, opportunity_id, name)
        get_crm_store().create_document(opportunity_id, agent_id="manual_upload", doc_type="solicitation",
                                        title=name, url=url, object_key=key)
        added += 1
    if not added:
        raise HTTPException(status_code=400, detail="Those files are empty")
    provision_bid_folders_task.delay(org, opportunity_id)
    queue_read(opportunity_id, org, only_if_new=False)
    return get_requirements_store().get(org, opportunity_id)


@router.post("/approve")
@guarded
def approve(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """A person confirms the list is right. This is what satisfies the task flow's
    'check requirements' step, so the next step comes up straight away."""
    org = _scope(opportunity_id, current_user)
    row = _found(get_requirements_store().approve(org, opportunity_id, (current_user.get("email") or "").lower()))
    from tasks.action_plan_tasks import plan_org_actions

    plan_org_actions.delay(org)
    # The list is agreed, so start writing.
    from tasks.proposal_tasks import queue_package

    queue_package(opportunity_id, org, _reader(current_user))
    return get_requirements_store().get(org, opportunity_id)


@router.post("/generate")
@guarded
def generate(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Write every document Collecct can, skipping those already written."""
    org = _scope(opportunity_id, current_user)
    from tasks.proposal_tasks import queue_package

    queue_package(opportunity_id, org, _reader(current_user))
    return get_requirements_store().get(org, opportunity_id)


class WriteRequest(BaseModel):
    note: str | None = None  # what the person wants the writer to know: an answer from the CO, a fix


@router.post("/items/{item_id}/write")
@guarded
def write_item(opportunity_id: str, item_id: str, body: WriteRequest | None = None,
               current_user: dict = Depends(get_current_user)) -> dict:
    """Write, or rewrite, one document. A note is kept on the line, so every later rewrite of
    this document still knows it."""
    org = _scope(opportunity_id, current_user)
    from tasks.proposal_tasks import queue_item

    note = ((body.note if body else None) or "").strip()
    if note:
        if len(note) > 4000:
            raise HTTPException(status_code=400, detail="Keep the note under 4,000 characters.")
        get_requirements_store().add_writer_note(org, opportunity_id, item_id, note,
                                                 current_user.get("email") or "")
    queue_item(opportunity_id, org, item_id, _reader(current_user))
    return get_requirements_store().get(org, opportunity_id)


# ---- the chat beside each document -----------------------------------------------------------

class PickedParagraph(BaseModel):
    block_id: str
    text: str  # the paragraph as the person saw it: the edit is refused if the file changed


class ChatMessage(BaseModel):
    message: str
    target: PickedParagraph | None = None  # a paragraph picked in the preview


def _item(org: str, opportunity_id: str, item_id: str) -> dict:
    row = get_requirements_store().get(org, opportunity_id) or {}
    item = next((i for i in row.get("items") or [] if i["id"] == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="That document isn't on the list.")
    return item


@router.get("/items/{item_id}/chat")
@guarded
def get_chat(opportunity_id: str, item_id: str, after: str | None = None,
             current_user: dict = Depends(get_current_user)) -> dict:
    """The document's chat (new messages only, with `after`) and what the writer is doing now."""
    from client.writer_thread_store import get_writer_thread_store

    from datetime import datetime, timedelta, timezone

    org = _scope(opportunity_id, current_user)
    item = _item(org, opportunity_id, item_id)
    chat_status = item.get("chat_status")
    # An answer whose worker died (a deploy, a restart) never clears its flag; without this the
    # chat would say "thinking" forever and refuse new messages.
    started = item.get("chat_at")
    if chat_status and started and started.replace(tzinfo=started.tzinfo or timezone.utc) < \
            datetime.now(timezone.utc) - timedelta(minutes=12):  # an edit stamps chat_at as it goes
        get_requirements_store().edit_item(org, opportunity_id, item_id, {"chat_status": None})
        chat_status = None
    return {
        "messages": get_writer_thread_store().list(org, opportunity_id, item_id, after=after),
        "gen_status": item.get("gen_status"),
        "chat_status": chat_status,
        "written": any(f.get("generated") for f in item.get("files") or []),
    }


@router.post("/items/{item_id}/chat")
@guarded
def send_chat(opportunity_id: str, item_id: str, body: ChatMessage,
              current_user: dict = Depends(get_current_user)) -> dict:
    """One message to the writer. A question is answered without touching the file; a change
    is kept as an instruction (like a rewrite note, so later rewrites still know it) and the
    document is rewritten. Before the first draft, every message is an instruction."""
    from agent.proposal_writer import classify_message
    from client.writer_thread_store import get_writer_thread_store
    from tasks.proposal_tasks import (ANSWERING, EDITING, QUEUED, WRITING, answer_task,
                                      edit_paragraph_task, queue_item)

    org = _scope(opportunity_id, current_user)
    text = (body.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Type a message first.")
    if len(text) > 4000:
        raise HTTPException(status_code=400, detail="Keep the message under 4,000 characters.")
    item = _item(org, opportunity_id, item_id)
    if item.get("gen_status") in (QUEUED, WRITING) or item.get("chat_status") in (ANSWERING, EDITING):
        raise HTTPException(status_code=409, detail="The writer is still working. Send this when it's done.")

    thread = get_writer_thread_store()
    email = current_user.get("email") or ""
    picked = body.target
    if picked and not (picked.text or "").strip():
        raise HTTPException(status_code=400, detail="Pick the paragraph again.")
    shown = f"On “{_clip(picked.text)}”: {text}" if picked else text
    thread.add(org, opportunity_id, item_id, "user", shown, by=email)
    written = any(f.get("generated") for f in item.get("files") or [])
    last_ai = next((m["text"] for m in reversed(thread.list(org, opportunity_id, item_id))
                    if m["role"] == "ai"), "")
    intent = classify_message(text, last_ai) if written else "change"

    if picked and written and intent == "change":
        # Only that paragraph, in the file as it stands. Not a writer note: "make this shorter"
        # is about one paragraph, and a full rewrite reads the file, so the change is kept anyway.
        from datetime import datetime, timezone

        get_requirements_store().edit_item(org, opportunity_id, item_id,
                                           {"chat_status": EDITING, "chat_at": datetime.now(timezone.utc)})
        try:
            edit_paragraph_task.delay(opportunity_id, org, item_id, picked.block_id, picked.text, text,
                                      _reader(current_user))
        except Exception:  # noqa: BLE001
            logger.exception("Writer chat: couldn't queue a paragraph edit on %s", item_id)
            get_requirements_store().edit_item(org, opportunity_id, item_id, {"chat_status": None})
            raise HTTPException(status_code=503, detail="Couldn't reach the writer. Please try again.")
        return {"intent": "edit"}
    if picked and intent != "change":
        text = f"About this paragraph: “{picked.text}”\n\n{text}"

    if intent == "change":
        get_requirements_store().add_writer_note(org, opportunity_id, item_id, text, email)
        queue_item(opportunity_id, org, item_id, _reader(current_user))
    else:
        from datetime import datetime, timezone

        get_requirements_store().edit_item(org, opportunity_id, item_id,
                                           {"chat_status": ANSWERING, "chat_at": datetime.now(timezone.utc)})
        try:
            answer_task.delay(opportunity_id, org, item_id, text, _reader(current_user))
        except Exception:  # noqa: BLE001
            logger.exception("Writer chat: couldn't queue an answer on %s", item_id)
            get_requirements_store().edit_item(org, opportunity_id, item_id, {"chat_status": None})
            raise HTTPException(status_code=503, detail="Couldn't reach the writer. Please try again.")
    return {"intent": intent}


def _clip(text: str, n: int = 90) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


@router.get("/items/{item_id}/preview")
@guarded
def preview(opportunity_id: str, item_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """The drafted document as it is in the bid folder now, block by block, for the in-app preview.
    Read from the file itself, so edits people made in Word or Google Docs show."""
    from tasks.proposal_tasks import _current_file
    from utils.doc_blocks import blocks

    org = _scope(opportunity_id, current_user)
    item = _item(org, opportunity_id, item_id)
    try:
        got = _current_file(org, item)
    except Exception:  # noqa: BLE001
        logger.exception("Preview: couldn't read the file for %s", item_id)
        raise HTTPException(status_code=502, detail="Couldn't open the file in the bid folder. Try again in a moment.")
    if not got:
        return {"blocks": [], "title": None, "edit_url": None}
    record, content = got
    if content[:5] == b"%PDF-":
        # The government's own form, kept as it came. An answer, not an error: as an error the
        # screen kept asking again and sat on "Opening the file…".
        forms = [x for x in item.get("files") or [] if x.get("generated")]
        return {"blocks": [], "title": record.get("title"), "edit_url": (forms[0] if forms else {}).get("edit_url"),
                "note": ("These are the government's own forms, kept exactly as they were posted with your company's "
                         "blocks filled in. Open each file in the folder to complete and sign it. "
                         if len(forms) > 1 else
                         "This is the government's own form, kept exactly as it was posted with your company's "
                         "blocks filled in. Open it in the folder to complete and sign it. ")
                        + "It can't be edited here."}
    if not (record.get("title") or "").lower().endswith(".docx") and content[:2] == b"PK":
        # The government's own sheet or deck, filled in: a spreadsheet has no paragraphs to show.
        f = next((x for x in item.get("files") or [] if x.get("generated")), {})
        return {"blocks": [], "title": record.get("title"), "edit_url": f.get("edit_url"),
                "note": "This is the government's own file with your company's answers in it. Open it in the "
                        "folder to check and complete it. It can't be edited here."}
    try:
        out = blocks(content)
    except Exception:  # noqa: BLE001
        logger.exception("Preview: couldn't read the .docx for %s", item_id)
        raise HTTPException(status_code=422, detail="This file can't be shown here. Open it in the folder instead.")
    f = next((x for x in item.get("files") or [] if x.get("generated")), {})
    return {"blocks": out, "title": record.get("title"), "edit_url": f.get("edit_url")}


def _package_files(org: str, opportunity_id: str, row: dict, *, due_only: bool = True,
                   folders: bool = False, pricing: bool = True) -> list[tuple[str, bytes]]:
    """Every file on the checklist as it stands in the file storage now, as (unique name, bytes).

    `due_only` leaves out drafts prepared for later rounds: what goes to the government now must
    never carry them. `folders` puts each file under its round's folder, for the full download."""
    from utils import bid_files
    from utils.scrub import clean_file

    crm = get_crm_store()
    out: list[tuple[str, bytes]] = []
    used: set[str] = set()
    # Every file's record in one query, not one query per file.
    docs = crm.documents_by_id([f["id"] for i in row.get("items") or [] for f in i.get("files") or []])
    for item in row.get("items") or []:
        if due_only and not item.get("due_now", True):
            continue
        if not pricing and is_price_line(item):  # this person may not take the price files out
            continue
        prefix = ""
        if folders and item.get("phase"):
            tag = "Submit now" if item.get("due_now", True) else "Prepared for later"
            prefix = f"Phase {item.get('phase_order') or ''} - {tag}/".replace("  ", " ")
        for f in item.get("files") or []:
            if due_only and f.get("working"):
                continue  # our working file behind the government's own (PriceIQ's workbook): not sent
            doc = docs.get(str(f["id"]))
            if not doc or not doc.get("sharepoint_item_id"):
                continue
            base, ext = os.path.splitext(f["title"])
            name, n = prefix + f["title"], 2
            while name in used:
                name, n = f"{prefix}{base} ({n}){ext}", n + 1
            try:
                content = bid_files.read(org, doc)
            except Exception as exc:  # noqa: BLE001 — moved, deleted, or SharePoint is down
                logger.warning("Couldn't fetch %s from file storage: %s", f["title"], exc)
                raise HTTPException(status_code=502, detail=f"Couldn't fetch {f['title']} from your file storage.")
            used.add(name)
            # The package leaves the company (download or email): clean every file in it, a
            # person's own uploads included, whose own properties are kept.
            out.append((name, clean_file(name, content)))
    return out


@router.get("/package.zip")
@guarded
def download_package(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> Response:
    """All the bid's files in one download."""
    org = _scope(opportunity_id, current_user)
    _need_download(current_user)
    row = _found(get_requirements_store().get(org, opportunity_id))
    # The download is every round's documents, each in its round's folder, and nothing else.
    files = _package_files(org, opportunity_id, row, due_only=False, folders=True,
                           pricing=can_see_pricing(current_user))
    if not files:
        raise HTTPException(status_code=404, detail="No files yet")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files:
            z.writestr(name, content)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="bid-package.zip"'})


def _outstanding(row: dict) -> list[str]:
    """What still stands between this package and being sendable, in plain words."""
    out = []
    for i in row.get("items") or []:
        if not i.get("due_now", True) or i.get("replaced_by_package"):
            continue  # a later round's draft, or a line the package wrote as sections, holds nothing up
        kind = i.get("production", "write")
        title = i.get("title")
        if kind == "sign" and not i.get("files"):
            out.append(f"Needs your signature: {title}")
        elif kind == "price" and not i.get("files"):
            out.append(f"Waiting for pricing: {title}")
        elif kind == "provide" and not i.get("files"):
            out.append(f"Needs uploading: {title}")
        elif kind == "write" and not i.get("files"):
            out.append(f"Not written yet: {title}")
        elif i.get("gaps"):
            out.append(f"{len(i['gaps'])} thing(s) to fix in: {title}")
        told = ((i.get("pricing") or {}).get("placed") or {}).get("gaps") or []
        if kind == "price" and told:  # what the price agent said a person must still do to the price file
            out.append(f"{len(told)} thing(s) to check in the price: {title}")
    return out


def _size_warning(row: dict, files: list[tuple[str, bytes]]) -> str | None:
    """The solicitation's own email size limit, if it states one in MB."""
    rule = (row.get("submission") or {}).get("file_rules") or ""
    m = re.search(r"(\d+)\s*MB", rule, re.I)
    total = sum(len(c) for _, c in files) / (1024 * 1024)
    if m and total > int(m.group(1)):
        return (f"These files total {total:.1f} MB and the limit is {m.group(1)} MB per email. "
                "Split them across emails.")
    return None


@router.post("/email")
@guarded
def build_email(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Write the submission email from the solicitation's rules and the files on the checklist."""
    org = _scope(opportunity_id, current_user)
    store = get_requirements_store()
    row = _found(store.get(org, opportunity_id))
    from agent.proposal_writer import draft_email
    from utils.organizations import user_display_name

    opp = get_crm_store().get_opportunity(opportunity_id, org)
    names = [f["title"] for i in row.get("items") or [] for f in i.get("files") or [] if not f.get("working")]
    try:
        email = draft_email(org, opp, row, names, user_display_name(current_user.get("email") or ""))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Submission email failed for %s: %s", opportunity_id, exc)
        raise HTTPException(status_code=502, detail="Couldn't write the email. Please try again.")
    return store.set_email(org, opportunity_id, email.model_dump())


class EmailEdit(BaseModel):
    to: list[str]
    subject: str
    body: str


@router.get("/email/check")
@guarded
def email_check(opportunity_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    """What's still outstanding, shown beside the email before a draft is created."""
    org = _scope(opportunity_id, current_user)
    return {"outstanding": _outstanding(_found(get_requirements_store().get(org, opportunity_id)))}


@router.post("/email/outlook")
@guarded
def create_outlook_draft(opportunity_id: str, body: EmailEdit,
                         current_user: dict = Depends(get_current_user)) -> dict:
    """Put the email and every file in the user's OWN Outlook Drafts. It is never sent from here."""
    org = _scope(opportunity_id, current_user)
    _need_download(current_user)  # a draft with every file attached is a download by another name
    if not body.subject.strip():
        raise HTTPException(status_code=400, detail="The email needs a subject.")
    store = get_requirements_store()
    row = _found(store.get(org, opportunity_id))
    store.set_email(org, opportunity_id, body.model_dump())
    files = _package_files(org, opportunity_id, row, pricing=can_see_pricing(current_user))
    from utils.outlook_draft import OutlookNotConnected, create_draft

    try:
        draft = create_draft((current_user.get("email") or "").lower(), body.to, body.subject,
                             body.body, files)
    except OutlookNotConnected:
        raise HTTPException(status_code=409, detail="Connect Outlook first (Contacts page).")
    except Exception as exc:  # noqa: BLE001
        logger.error("Outlook draft failed for %s: %s", opportunity_id, exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Outlook couldn't create the draft. Please try again.")
    return {"created": True, "web_link": draft.get("web_link"), "attachments": len(files),
            "warning": _size_warning(row, files)}
