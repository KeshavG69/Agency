"""Contract background work: the AI read of a won bid's files into suggested deliverables."""
from __future__ import annotations

import logging

from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="contracts.read", max_retries=2, default_retry_delay=30)
def read_contract_task(self, contract_id: str, organization_id: str) -> dict:
    from agent.contract_reader import DELIVERABLE_FOCUS, read_contract
    from client.contract_store import get_contract_store
    from client.crm_store import get_crm_store
    from utils.solicitation_files import gather_files

    store = get_contract_store()
    contract = store.get(contract_id, organization_id, None, True)
    if contract is None or not contract.get("opportunity_id"):
        return {"contract_id": contract_id, "skipped": "no bid files"}
    opp = get_crm_store().get_opportunity(contract["opportunity_id"], organization_id)
    if opp is None:
        store.set_reading(contract_id, organization_id, "failed",
                          message="The bid this contract came from is gone, so there's nothing to read.")
        return {"contract_id": contract_id, "status": "failed"}

    store.set_reading(contract_id, organization_id, "reading")
    try:
        files = gather_files({**opp, "id": contract["opportunity_id"]}, focus=DELIVERABLE_FOCUS)
        if not files.text.strip():
            store.set_reading(contract_id, organization_id, "failed",
                              message="The bid's files have no readable text.")
            return {"contract_id": contract_id, "status": "failed"}
        from app.settings import settings

        reading, verified = read_contract(contract.get("title") or "this contract",
                                          files.fitted(settings.REQUIREMENTS_READ_CHARS))
    except Exception as exc:  # noqa: BLE001 — a dropped connection is worth a retry
        if self.request.retries < self.max_retries:
            logger.warning("Contract read failed for %s, retrying: %s", contract_id, exc)
            raise self.retry(exc=exc)
        # Plain text only: this message is shown in the browser. The raw error is logged.
        logger.exception("Contract read failed for good for %s", contract_id)
        store.set_reading(contract_id, organization_id, "failed",
                          message="Couldn't read the contract's files. Try again.")
        return {"contract_id": contract_id, "status": "failed"}

    items = [{**d.model_dump(), "verified": ok} for d, ok in zip(reading.deliverables, verified)]
    store.save_suggestions(contract_id, organization_id, items, summary=reading.summary,
                           from_summary=files.from_summary)
    return {"contract_id": contract_id, "status": "ready", "suggestions": len(items)}


def queue_read(contract_id: str, organization_id: str) -> bool:
    """Ask for a read in the background. Never raises: the contract exists either way."""
    try:
        read_contract_task.delay(contract_id, organization_id)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("Could not queue the contract read for %s", contract_id)
        return False
