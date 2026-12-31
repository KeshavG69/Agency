"""Price a bid with PriceIQ, the organisation's own connected pricing account.

One click on a pricing line of the checklist: Collecct sends the solicitation it has read as one
file (PriceIQ reads only the first file it is given), waits for PriceIQ to work out the staffing
and the price, then keeps the total on the line and files PriceIQ's Excel workbook in the bid's
Response folder. The result is a DRAFT for a person to review in PriceIQ: when a solicitation
names no positions PriceIQ estimates the staffing, and an account with no indirect rates of its
own is priced on generic ones.

Money: PriceIQ charges the organisation's saved card for each proposal after its first. So the
upload happens AT MOST ONCE per click. This task never retries, the line is claimed in one step
before it is queued, and PriceIQ's proposal id is saved before the wait begins, so a run that
is picked up again carries on waiting for the same proposal and never uploads a second one.
"""
from __future__ import annotations

import io
import logging
import re
import time
from datetime import datetime, timedelta, timezone

from app.worker import celery_app
from client import priceiq
from client.crm_store import get_crm_store
from client.requirements_store import get_requirements_store

logger = logging.getLogger(__name__)

QUEUED, PRICING, PRICED, FAILED = "queued", "pricing", "priced", "failed"
_WAIT_SECONDS, _EVERY = 35 * 60, 20
_STUCK = timedelta(minutes=45)  # a run this old died with its worker: the line may be claimed again
SEND_CHARS = 400_000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def claim(organization_id: str, opportunity_id: str, item_id: str, by_email: str) -> bool:
    """Mark the line as being priced, only if no run has it. One step, so two clicks that land
    together start one pricing (and one charge), not two. A proposal id already on the line is
    kept: the run that follows waits for that proposal instead of uploading again."""
    store = get_requirements_store()
    busy = {"$elemMatch": {"id": item_id, "$or": [
        {"pricing.status": {"$nin": [QUEUED, PRICING]}},
        {"pricing.started_at": {"$lt": _now() - _STUCK}},
    ]}}
    r = store.rows.update_one(
        {"organization_id": organization_id, "opportunity_id": opportunity_id, "items": busy},
        {"$set": {"items.$.pricing.status": QUEUED, "items.$.pricing.error": None,
                  "items.$.pricing.started_at": _now(), "items.$.pricing.started_by": by_email,
                  "updated_at": _now()}},
    )
    return r.modified_count == 1


def line_to_price(items: list[dict]) -> dict | None:
    """The one checklist line a package build prices by itself, or None.

    One bid is one PriceIQ proposal, so one line: the price line of the round due now, else the
    first one. None when ANY price line already has a pricing on it (running, done or failed):
    a rebuild must never start a second proposal, which is a second charge. Pricing again is a
    person's click."""
    lines = [i for i in items if i.get("production") == "price" and not i.get("replaced_by_package")]
    if not lines or any((i.get("pricing") or {}).get("status") for i in lines):
        return None
    return next((i for i in lines if i.get("due_now")), lines[0])


def price_with_build(organization_id: str, opportunity_id: str, by_email: str | None) -> str | None:
    """Start PriceIQ pricing as part of a package build, with nobody clicking. Returns the id of
    the line being priced, or None when there is nothing to do: PriceIQ not connected, no card
    or no credit there, no price line, or the bid was priced before. Never raises: pricing is an
    extra, and a problem here must not stop the documents being written."""
    try:
        from client import priceiq

        if not priceiq.connection(organization_id).get("connected"):
            return None
        row = get_requirements_store().get(organization_id, opportunity_id) or {}
        line = line_to_price(row.get("items") or [])
        if line is None or not priceiq.quote(organization_id).get("can_price"):
            return None
        if not claim(organization_id, opportunity_id, line["id"], (by_email or "").lower()):
            return None
        price_item_task.delay(opportunity_id, organization_id, line["id"])
        return line["id"]
    except Exception:  # noqa: BLE001
        logger.exception("Package %s: couldn't start PriceIQ pricing with the build", opportunity_id)
        return None


def solicitation_file(title: str, number: str | None, text: str) -> bytes:
    """The solicitation as Collecct read it, as one Word file."""
    from docx import Document

    doc = Document()
    doc.add_heading(title or "Solicitation", level=1)
    if number:
        doc.add_paragraph(f"Solicitation number: {number}")
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text[:SEND_CHARS])  # Word refuses control characters
    for block in clean.split("\n"):
        if block.strip():
            doc.add_paragraph(block.rstrip())
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


_FILE = re.compile(r"^===== FILE: (.+?) =====[ \t]*\n", re.M)


def pricing_text(text: str, wanted: list[str] | None) -> tuple[str, list[str]]:
    """The part of the solicitation that PriceIQ is sent: (text, the files it is made of).

    When the package was built, the agent that read every round named the files that define the
    work to be priced (BidPhases.pricing_files): the statement of work, labor categories, the
    pricing template. Those sections are sent, in the order named. Nobody chooses a file by
    hand. With no usable choice (a bid not yet built, or names that match no file), everything
    that was read is sent, as before."""
    listed = text.find("===== OTHER FILES IN THE PACKAGE (not read) =====")  # names only, no text
    body = text if listed < 0 else text[:listed]
    marks = list(_FILE.finditer(body))
    sections = {m.group(1).strip(): body[m.end():(marks[i + 1].start() if i + 1 < len(marks) else len(body))]
                for i, m in enumerate(marks)}
    lower = {n.lower(): n for n in sections}
    picked: list[str] = []
    for w in wanted or []:
        name = lower.get((w or "").strip().lower())
        if name and name not in picked:
            picked.append(name)
    if not picked:
        return text, list(sections)
    return "\n\n".join(f"===== FILE: {n} =====\n{sections[n].strip()}" for n in picked), picked


def result_fields(summary: dict, proposal_id: str) -> dict:
    """What the checklist line keeps of PriceIQ's answer."""
    labels = {str(p.get("year")): p.get("label") for p in summary.get("periods") or []}
    by_year = summary.get("by_year") or {}
    return {
        "status": PRICED, "error": None, "proposal_id": proposal_id, "priced_at": _now(),
        "total": (summary.get("totals") or {}).get("grand_total"),
        "periods": [{"label": labels.get(y) or f"Year {y}", "total": (v or {}).get("year_total")}
                    for y, v in sorted(by_year.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0)],
        "positions": summary.get("position_count"),
        "estimated_staffing": len(summary.get("staffing_not_from_document") or []),
        "review_url": priceiq.review_url(proposal_id),
    }


@celery_app.task(name="pricing.price_item", max_retries=0)
def price_item_task(opportunity_id: str, organization_id: str, item_id: str) -> dict:
    from tasks.proposal_tasks import free_name
    from utils import bid_files

    store, crm = get_requirements_store(), get_crm_store()

    def line() -> dict | None:
        row = store.get(organization_id, opportunity_id) or {}
        return next((i for i in row.get("items") or [] if i.get("id") == item_id), None)

    def keep(**fields) -> None:
        store.edit_item(organization_id, opportunity_id, item_id, {f"pricing.{k}": v for k, v in fields.items()})

    def note(text: str) -> None:
        """A progress line for the screen. Best effort: a database blip while saving it must
        never end a run that PriceIQ is still working on (and may already have charged for)."""
        try:
            keep(stage=text[:160])
        except Exception:  # noqa: BLE001
            logger.warning("Pricing: couldn't save the progress note for %s", opportunity_id)

    item = line()
    if item is None:
        return {"item_id": item_id, "skipped": "not found"}
    try:
        proposal_id = (item.get("pricing") or {}).get("proposal_id")
        if not proposal_id:
            opp = crm.get_opportunity(opportunity_id, organization_id) or {}
            text = store.source_text(organization_id, opportunity_id)
            if not text.strip():
                raise priceiq.PriceIQError("Open the Requirements tab first, so Collecct can read the solicitation.")
            from client.package_store import get_package_store

            chosen = ((get_package_store().get(organization_id, opportunity_id, full=True) or {}).get("bid") or {})
            text, sent = pricing_text(text, chosen.get("pricing_files"))
            keep(sent_files=sent)
            number = opp.get("solicitation_number")
            name = (opp.get("title") or "Solicitation")[:150]
            content = solicitation_file(name, number, text)
            keep(status=PRICING, started_at=_now())
            proposal_id = priceiq.upload(organization_id, name, number, "solicitation.docx", content)
            keep(proposal_id=proposal_id)  # before the wait: a rerun must find it and never upload again
        else:
            keep(status=PRICING, started_at=_now())

        deadline = time.time() + _WAIT_SECONDS
        misses = 0
        while True:
            try:
                st = priceiq.status(organization_id, proposal_id)
                misses = 0
            except priceiq.PriceIQError:
                # One missed answer is not a failed pricing. Give up only if PriceIQ stays silent.
                misses += 1
                if misses >= 6 or time.time() > deadline:
                    raise
                time.sleep(_EVERY)
                continue
            if st.get("status") == "completed":
                break
            if st.get("status") == "error":
                keep(proposal_id=None)  # that proposal is dead: trying again must start a new one
                raise priceiq.PriceIQError("PriceIQ couldn't price this solicitation. Open it in PriceIQ to see why, or try again.")
            if time.time() > deadline:
                # Reading the proposal itself makes PriceIQ close out one that stopped moving. If
                # it then calls it failed, forget it, so trying again starts a new one instead of
                # waiting on a proposal that will never finish.
                try:
                    if priceiq.summary(organization_id, proposal_id).get("status") == "error":
                        keep(proposal_id=None)
                        raise priceiq.PriceIQError("PriceIQ stopped working on this one. Try again to start a new pricing.")
                except priceiq.PriceIQError as exc:
                    if "stopped working" in str(exc):
                        raise
                raise priceiq.PriceIQError("PriceIQ is still working on this. Check again in a few minutes.")
            note(str(st.get("message") or ""))
            time.sleep(_EVERY)

        summary = priceiq.summary(organization_id, proposal_id)
        if not summary.get("ready"):
            raise priceiq.PriceIQError("PriceIQ finished but has no price to read yet. Try again in a minute.")
        fields = result_fields(summary, proposal_id)
        fields["file_note"] = None  # an earlier run's "workbook couldn't be fetched" must not outlive a run that fetches it

        # The workbook goes in the bid's Response folder with everything else, and on the line.
        try:
            # The workbook is part of PriceIQ's advanced analysis, which is paid for separately
            # (the person saw both charges as one total before starting). Bought here, once.
            note("Running PriceIQ's advanced analysis")
            from client.subcontractor_store import get_subcontractor_store

            team = [s["name"] for s in get_subcontractor_store().list(organization_id, opportunity_id)]
            bought = priceiq.advanced_result(organization_id, proposal_id, team)
            fields["advanced"] = bought["ok"]
            # What the workbook was given, so the screen can say each has a sheet waiting for its
            # work, or that this PriceIQ could not take them.
            fields["subcontractors"] = bought["subcontractors"]
            fields["subcontractors_missed"] = bool(team) and not bought["subcontractors"]
            book = priceiq.workbook(organization_id, proposal_id)
            row = store.get(organization_id, opportunity_id) or {}
            item = line() or item
            name = free_name(row, item_id, "PriceIQ pricing.xlsx")
            saved = bid_files.save(organization_id, opportunity_id, name, book, bid_files.RESPONSE)
            files = item.get("files") or []
            same = next((f for f in files if f["title"] == name), None)
            doc_id = bid_files.record(opportunity_id, "priceiq", "pricing", name, saved, same and same["id"])
            entry = {"id": doc_id, "title": name, "size": len(book), "edit_url": saved["edit_url"]}
            store.edit_item(organization_id, opportunity_id, item_id,
                            {"files": [*[f for f in files if f is not same], entry]})
        except bid_files.NoSharePoint as exc:
            fields["file_note"] = str(exc)
        except priceiq.PriceIQError as exc:
            fields["file_note"] = (str(exc) if str(exc) == priceiq.ADVANCED_UNPAID
                                   else f"The price is in, but the workbook couldn't be fetched. {exc}")

        store.edit_item(organization_id, opportunity_id, item_id,
                        {f"pricing.{k}": v for k, v in {**fields, "stage": None}.items()})
        logger.info("Pricing: %s priced by PriceIQ (%s positions)", opportunity_id, fields.get("positions"))
        return {"item_id": item_id, "status": PRICED}
    except priceiq.PriceIQError as exc:  # its text is already a sentence for the person
        keep(status=FAILED, error=str(exc), stage=None)
        return {"item_id": item_id, "status": FAILED}
    except Exception:  # noqa: BLE001 — never a raw error on the screen
        logger.exception("Pricing %s failed", opportunity_id)
        keep(status=FAILED, error="Couldn't finish pricing this bid. Try again in a few minutes.", stage=None)
        return {"item_id": item_id, "status": FAILED}
