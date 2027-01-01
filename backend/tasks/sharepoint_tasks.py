"""Celery task — crawl SharePoint structure (+ ACL) into the knowledge graph.

Triggered after the user connects SharePoint. Crawls via Microsoft GRAPH
(`sharepoint_graph_client`) — structure + per-file ACL roster (permitted_emails /
org_wide) — plus, when connected, the SharePoint REST account for EXACT site-group
member emails (Graph can't expand those). Clear-then-rebuilds so the graph always
mirrors current SharePoint.
"""
import logging

from bson import ObjectId

from app.worker import celery_app
from client.sharepoint_graph import clear_structure, upsert_structure
from utils import google_drive
from utils.composio_utils import sharepoint_entity
from utils.file_store import GOOGLE_DRIVE, is_current, provider
from utils.organizations import get_organization_crud
from utils.sharepoint_graph_client import crawl_all_sites_graph, graph_account, sp_rest_account

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=20)
def sync_sharepoint_structure_task(self, organization_id: str, with_acl: bool = True) -> dict:
    """Crawl every site (structure + ACL) and rebuild ONE org's structure graph.

    Reads SharePoint through THIS ORG's own connected accounts (resolved from the org's
    SharePoint entity) and writes the result to the org's graph (`organization_id`).
    """
    org = (organization_id or "").strip()
    if not org:
        logger.warning("sync_sharepoint_structure_task missing organization_id — skipping.")
        return {"crawled": 0, "graphed": 0, "organization_id": None}

    entity = sharepoint_entity(org)
    storage = provider(org)
    if not storage:
        logger.warning("No file storage connected for org %s — an admin must connect it.", org)
        return {"crawled": 0, "graphed": 0, "organization_id": org, "no_connection": True}
    on_google = storage == GOOGLE_DRIVE
    g_account = google_drive.account(org) if on_google else graph_account(entity)
    sp_account = sp_rest_account(entity) if with_acl and not on_google else None
    if with_acl and not on_google and not sp_account:
        logger.warning("No SharePoint REST connection for org %s — site-group grants will "
                       "degrade to org-wide (company-internal) instead of exact emails.", org)

    excluded_paths = set(get_organization_crud().get_sharepoint_excluded_paths(ObjectId(org)))
    if excluded_paths:
        logger.info("Org %s excludes %d SharePoint path(s) from ingestion", org, len(excluded_paths))

    try:
        if on_google:
            shared = set(get_organization_crud().get_drive_shared_paths(ObjectId(org)))
            nodes = google_drive.crawl(g_account, with_acl=with_acl, excluded_paths=excluded_paths,
                                       shared_paths=shared)
        else:
            nodes = crawl_all_sites_graph(with_acl=with_acl, account_id=g_account, sp_account=sp_account,
                                          excluded_paths=excluded_paths)
    except Exception as exc:  # transient Graph / Composio errors -> retry
        logger.warning("SharePoint crawl failed: %s", exc)
        raise self.retry(exc=exc)
    logger.info("Crawled %d SharePoint structure nodes (acl=%s, exact_acl=%s)",
               len(nodes), with_acl, bool(sp_account))

    # Safety: a zero-node result is almost always a transient all-sites failure (the crawl
    # swallows per-site errors), NOT a genuinely empty tenant. Clearing on that would WIPE the
    # org's graph, so keep the existing graph instead of rebuilding to empty.
    if not nodes:
        logger.warning("SharePoint crawl returned 0 nodes for org %s — keeping the existing "
                       "graph (likely transient, not an empty tenant).", org)
        return {"crawled": 0, "graphed": 0, "organization_id": org, "kept_existing": True}

    # Guard against a race with a concurrent disconnect: the crawl above can take a while, and
    # if an admin disconnected SharePoint mid-crawl (Composio deletes the connection + this same
    # task's own clear_structure runs on disconnect), persisting stale data now would resurrect
    # the org's graph right after they explicitly cleared it.
    if provider(org) != storage:
        logger.warning("Storage was disconnected mid-crawl for org %s — discarding this "
                       "crawl's results instead of resurrecting a cleared graph.", org)
        return {"crawled": len(nodes), "graphed": 0, "organization_id": org, "disconnected_mid_crawl": True}

    # Clear-then-rebuild THIS org's graph, only after a successful non-empty crawl. A write
    # failure here (e.g. a stale FalkorDB connection after several idle minutes spent on the
    # Composio/Graph crawl — see graph_store.py's health_check_interval fix) must RETRY the
    # task, not silently report "succeeded" with graphed=0 — that would look identical to a
    # healthy sync to anything watching the task result, while the graph stays empty.
    try:
        clear_structure(org, keep_library=True)
        written = upsert_structure(nodes, org)
        logger.info("Rebuilt org %s SharePoint structure graph with %d nodes", org, written)
    except Exception as exc:  # noqa: BLE001 — transient graph connection issue -> retry
        logger.warning("SharePoint structure rebuild failed (will retry): %s", exc)
        raise self.retry(exc=exc)

    # Read what's IN the files: re-link the analysis we already have, queue new/changed files.
    from tasks.library_tasks import sync_library

    library = sync_library(org, nodes)
    return {"crawled": len(nodes), "graphed": written, "organization_id": org, "library": library}


def _file_solicitation_docs(org: str, opportunity_id: str, pointer: dict, crm) -> int:
    """Copy the opp's user-uploaded (manual_upload) documents from iDrive into the Bid's
    'Solicitation' subfolder, and record the SharePoint link on each CRM document.

    Idempotent — skips docs already filed (they carry a sharepoint_url). Best-effort per doc:
    a single failure is logged and never blocks the rest or the provisioning result."""
    import os
    import tempfile

    from client.idrive_storage import get_idrive_storage
    from utils.file_store import file_to_bid_subfolder

    docs = [d for d in crm.list_documents(opportunity_id) if d.get("agent_id") == "manual_upload"]
    storage = get_idrive_storage()
    filed = 0
    for d in docs:
        if d.get("sharepoint_url"):
            continue  # already in SharePoint
        key = d.get("object_key")
        if not key:
            logger.warning("Solicitation doc %s has no object_key — can't file to SharePoint", d.get("id"))
            continue
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp()
            os.close(fd)
            storage.download_document(key, tmp_path)
            with open(tmp_path, "rb") as fh:
                content = fh.read()
            sp = file_to_bid_subfolder(org, pointer, "Solicitation", d.get("title") or "document", content)
            if sp and sp.get("sharepoint_url"):
                crm.update_document(d["id"], status="filed",
                                    sharepoint_url=sp["sharepoint_url"],
                                    sharepoint_item_id=sp.get("sharepoint_item_id"))
                filed += 1
        except Exception as exc:  # noqa: BLE001 — one bad doc must not fail the whole provisioning
            logger.warning("Filing solicitation doc %s to SharePoint failed: %s", d.get("id"), exc)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)
    if filed:
        logger.info("Filed %d solicitation doc(s) into the Solicitation folder for opp %s", filed, opportunity_id)
    return filed


_MAX_SAM_FILE = 60 * 1024 * 1024


def _file_sam_docs(org: str, opportunity_id: str, opp: dict, pointer: dict, crm) -> int:
    """Copy the solicitation files SAM.gov holds for this bid into its 'Solicitation' folder.

    A bid added from a SAM.gov link (or found by the daily scan) had its files read for their
    text and nothing else, so the folder stayed empty and people went back to SAM.gov for the
    RFQ (2027-01-01). Only the files chosen for reading are copied. Idempotent: a file already
    recorded for this bid is skipped. Best-effort per file, like the uploads above."""
    import httpx

    from utils.file_store import file_to_bid_subfolder
    from utils.sam_documents import _HEADERS, DOWNLOAD_URL

    # Every file the government posted and a person can open, not only the ones the Analyst's
    # first read had room for: "Personnel Qualifications" and "Labor Mix" were left out of the
    # folder for being ninth and tenth on the list. Links, withdrawn files, older versions and
    # files SAM.gov won't hand over are the only ones skipped.
    def _files_it(a: dict) -> bool:
        why = str(a.get("reason") or "")
        return bool(a.get("selected")) or why.startswith(("over the ", "boilerplate", "could not be read"))

    wanted = [a for a in ((opp.get("sam_documents") or {}).get("attachments") or [])
              if _files_it(a) and a.get("resource_id") and a.get("name")]
    if not wanted:
        return 0
    have = {d.get("title") for d in crm.list_documents(opportunity_id) if d.get("agent_id") == "sam_gov"}
    filed = 0
    for a in wanted:
        if a["name"] in have or (a.get("size") or 0) > _MAX_SAM_FILE:
            continue
        try:
            resp = httpx.get(DOWNLOAD_URL.format(rid=a["resource_id"]), headers=_HEADERS,
                             timeout=120, follow_redirects=True)
            resp.raise_for_status()
            if not resp.content or len(resp.content) > _MAX_SAM_FILE:
                continue
            sp = file_to_bid_subfolder(org, pointer, "Solicitation", a["name"], resp.content)
            if sp and sp.get("sharepoint_url"):
                doc_id = crm.create_document(opportunity_id, agent_id="sam_gov", doc_type="solicitation",
                                             title=a["name"], url=sp["sharepoint_url"])
                crm.update_document(doc_id, status="filed", sharepoint_url=sp["sharepoint_url"],
                                    sharepoint_item_id=sp.get("sharepoint_item_id"))
                filed += 1
        except Exception as exc:  # noqa: BLE001 — one file must not fail the folder
            logger.warning("Filing SAM.gov file %s for %s failed: %s", a.get("name"), opportunity_id, exc)
    if filed:
        logger.info("Filed %d SAM.gov file(s) into the Solicitation folder for opp %s", filed, opportunity_id)
    return filed


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30, name="sharepoint.provision_bid")
def provision_bid_folders_task(self, organization_id: str, opportunity_id: str) -> dict:
    """Create the SharePoint Bid folder tree for one opportunity, store the pointer, and file the
    opp's uploaded documents into its 'Solicitation' subfolder.

    Fired when an opportunity is flipped to Bid. Idempotent — reuses an existing folder and skips
    already-filed docs. RuntimeError (SharePoint not connected / not crawled) is treated as a
    graceful skip (no retry); transient Graph/network errors retry.
    """
    org = (organization_id or "").strip()
    from client.crm_store import get_crm_store

    crm = get_crm_store()
    opp = crm.get_opportunity(opportunity_id, org)
    if not opp:
        return {"skipped": "opportunity not found", "opportunity_id": opportunity_id}

    from utils.file_store import provision_bid_folders
    from utils.sharepoint_writer import SharePointWriteError

    pointer = opp.get("sharepoint_folder")
    if not is_current(org, pointer):
        try:
            pointer = provision_bid_folders(org, opp)
        except RuntimeError as exc:  # precondition: not connected / not crawled — expected, skip
            logger.warning("Bid folder provisioning skipped for %s: %s", opportunity_id, exc)
            return {"skipped": str(exc), "opportunity_id": opportunity_id}
        except SharePointWriteError as exc:  # deterministic (bad name / 403 no scope) — surface, no retry
            logger.error("Bid folder provisioning error for %s: %s", opportunity_id, exc)
            return {"error": str(exc), "opportunity_id": opportunity_id}
        except Exception as exc:  # transient (SharePointTransientError / network) -> retry
            logger.warning("Bid folder provisioning failed (transient) for %s: %s", opportunity_id, exc)
            raise self.retry(exc=exc)
        crm.set_sharepoint_folder(opportunity_id, org, pointer)
        logger.info("Stored SharePoint folder pointer for opportunity %s", opportunity_id)

    # File the opp's uploaded solicitation docs into the Solicitation subfolder (idempotent, so it
    # also catches up an opp whose folder already existed before this behavior). Best-effort.
    filed = _file_solicitation_docs(org, opportunity_id, pointer, crm)
    filed += _file_sam_docs(org, opportunity_id, opp, pointer, crm)
    return {"opportunity_id": opportunity_id, "folder": pointer.get("web_url"), "solicitation_docs_filed": filed}
