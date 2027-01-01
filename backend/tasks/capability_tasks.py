"""Build an opportunity's capability matrix in the background, and file it in SharePoint."""
import logging

from app.worker import celery_app
from client.capability_store import get_capability_store
from client.crm_store import get_crm_store
from client.requirements_store import get_requirements_store

logger = logging.getLogger(__name__)

FILE_NAME = "Capability Matrix.xlsx"
SUBFOLDER = "Capture Docs"


@celery_app.task(bind=True, name="capability.build", max_retries=1, default_retry_delay=30)
def build_capability_task(self, opportunity_id: str, organization_id: str,
                          employee_email: str | None = None) -> dict:
    from agent.capability_agent import build_matrix
    from agent.company_profile import company_card
    from client.graph_store import _embed_query

    store = get_capability_store()
    opp = get_crm_store().get_opportunity(opportunity_id, organization_id)
    if opp is None:
        return {"opportunity_id": opportunity_id, "skipped": "not found"}
    store.mark_building(organization_id, opportunity_id)

    source = get_requirements_store().source_text(organization_id, opportunity_id)
    if not source.strip():
        store.mark_failed(organization_id, opportunity_id,
                          "Open the Requirements tab first, so Collecct can read the solicitation.")
        return {"opportunity_id": opportunity_id, "status": "failed"}
    # Without library search every requirement would come back "nothing in the library" — a
    # matrix of false gaps that looks real. Say what's wrong instead.
    if _embed_query("capability probe") is None:
        store.mark_failed(organization_id, opportunity_id,
                          "Library search isn't available, so nothing can be scored. Check OPENAI_API_KEY.")
        return {"opportunity_id": opportunity_id, "status": "failed"}

    company = company_card(organization_id).get("name") or "the company"
    try:
        areas, contacts, stats = build_matrix(organization_id, opp, source, company, employee_email)
    except Exception as exc:  # noqa: BLE001
        from utils.ai_errors import OUT_OF_CREDITS, out_of_credits

        if out_of_credits(exc):
            logger.warning("Capability build: out of AI credits for %s", opportunity_id)
            store.mark_failed(organization_id, opportunity_id, OUT_OF_CREDITS)
            return {"opportunity_id": opportunity_id, "status": "failed"}
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        logger.exception("Capability build failed for %s", opportunity_id)
        store.mark_failed(organization_id, opportunity_id,
                          "Couldn't build the matrix this time. Try Rebuild in a few minutes.")
        return {"opportunity_id": opportunity_id, "status": "failed"}
    if not areas:
        store.mark_failed(organization_id, opportunity_id,
                          "No work requirements were found in the solicitation files.")
        return {"opportunity_id": opportunity_id, "status": "failed"}

    matrix = store.save(organization_id, opportunity_id, [a.model_dump() for a in areas], contacts, stats)
    matrix = mark_partners(opportunity_id, organization_id) or matrix
    _file(opportunity_id, organization_id, opp, matrix, company)
    return {"opportunity_id": opportunity_id, "status": "ready", **stats}


def _team_record(subs: list[dict]) -> str:
    """What is written down about each subcontractor, for matching them to gaps: the work and
    roles the company entered, its own note, and what was read from their files (the proven
    facts only). More than the writers' short list, which only points at the files."""
    out = []
    for s in subs:
        if not (s.get("name") or "").strip():
            continue
        profile = s.get("profile") or {}
        lines = [f"## {s['name'].strip()}",
                 f"Work on this bid: {s.get('work') or 'not stated'}",
                 f"Roles it brings: {s.get('roles') or 'not stated'}"]
        if (s.get("notes") or "").strip():
            lines.append(f"The company's own note: {s['notes'].strip()[:1500]}")
        if profile.get("summary"):
            lines.append(f"From its files: {profile['summary']}")
        lines += [f"- {f.get('text')}" for f in profile.get("facts") or [] if f.get("verified") and f.get("text")][:25]
        awards = [a.get("description") or a.get("title") for a in s.get("awards") or []]
        if any(awards):
            lines.append("USAspending awards: " + "; ".join(str(a)[:120] for a in awards[:8] if a))
        out.append("\n".join(lines))
    return "\n\n".join(out)


def mark_partners(opportunity_id: str, organization_id: str) -> dict | None:
    """Say which of the matrix's gaps a subcontractor on this bid covers. Never fatal: the matrix
    is whole without it. Returns the matrix as saved, or None when there was nothing to do."""
    from agent.capability_agent import partner_cover
    from client.subcontractor_store import get_subcontractor_store
    store = get_capability_store()
    matrix = store.get(organization_id, opportunity_id)
    if not matrix or not matrix.get("areas"):
        return None
    try:
        subs = get_subcontractor_store().list(organization_id, opportunity_id)
        cover = partner_cover(matrix, _team_record(subs), [s["name"] for s in subs if s.get("name")]) if subs else {}
    except Exception:  # noqa: BLE001
        logger.exception("Capability: couldn't match subcontractors to gaps for %s", opportunity_id)
        return None
    return store.set_partners(organization_id, opportunity_id, cover)


@celery_app.task(name="capability.partners", max_retries=0)
def mark_partners_task(opportunity_id: str, organization_id: str) -> dict:
    """Run again whenever the bid's subcontractors change (one researched, one removed)."""
    matrix = mark_partners(opportunity_id, organization_id)
    return {"opportunity_id": opportunity_id,
            "covered": ((matrix or {}).get("stats") or {}).get("covered_by_partner", 0)}


def _file(opportunity_id: str, organization_id: str, opp: dict, matrix: dict, company: str) -> None:
    """The Excel copy in the bid's Capture Docs folder. The matrix is still usable in Collecct if
    SharePoint isn't, so a failure here is noted, not fatal."""
    from utils import bid_files
    from utils.capability_xlsx import workbook

    store = get_capability_store()
    try:
        content = workbook(matrix, company, opp.get("solicitation_number"), opp.get("title"))
        saved = bid_files.save(organization_id, opportunity_id, FILE_NAME, content, SUBFOLDER)
        previous = (matrix.get("file") or {}).get("document_id")
        doc_id = bid_files.record(opportunity_id, "capability", "capability_matrix", FILE_NAME, saved, previous)
        store.set_file(organization_id, opportunity_id,
                       {"document_id": doc_id, "title": FILE_NAME, "edit_url": saved.get("edit_url")})
    except bid_files.NoSharePoint as exc:
        store.set_file(organization_id, opportunity_id, matrix.get("file"), str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Capability: couldn't file the workbook for %s: %s", opportunity_id, exc)
        store.set_file(organization_id, opportunity_id, matrix.get("file"), f"Couldn't save the Excel file: {exc}"[:300])


def queue_build(opportunity_id: str, organization_id: str, employee_email: str | None = None) -> None:
    get_capability_store().mark_building(organization_id, opportunity_id)
    build_capability_task.delay(opportunity_id, organization_id, employee_email)
