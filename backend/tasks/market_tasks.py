"""Research one bid's market in the background (agent/market_agent.py)."""
import logging

from app.worker import celery_app
from client.crm_store import get_crm_store
from client.market_store import get_market_store
from client.requirements_store import get_requirements_store

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="market.build", max_retries=1, default_retry_delay=30)
def build_market_task(self, opportunity_id: str, organization_id: str) -> dict:
    from agent.market_agent import research
    from client.llm_client import cost_meter

    store = get_market_store()
    opp = get_crm_store().get_opportunity(opportunity_id, organization_id)
    if opp is None:
        return {"opportunity_id": opportunity_id, "skipped": "not found"}
    store.mark_building(organization_id, opportunity_id)
    source = get_requirements_store().source_text(organization_id, opportunity_id)
    if not source.strip():
        store.mark_failed(organization_id, opportunity_id,
                          "Open What to submit first, so Collecct can read the solicitation.")
        return {"opportunity_id": opportunity_id, "status": "failed"}
    try:
        with cost_meter() as spent:
            intel = research(organization_id, {**opp, "id": opportunity_id}, source)
    except Exception as exc:  # noqa: BLE001
        from utils.ai_errors import OUT_OF_CREDITS, out_of_credits

        if out_of_credits(exc):
            store.mark_failed(organization_id, opportunity_id, OUT_OF_CREDITS)
            return {"opportunity_id": opportunity_id, "status": "failed"}
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        logger.exception("Market research failed for %s", opportunity_id)
        store.mark_failed(organization_id, opportunity_id,
                          "Couldn't research the market this time. Try again in a few minutes.")
        return {"opportunity_id": opportunity_id, "status": "failed"}
    store.save(organization_id, opportunity_id, {**intel, "cost": spent.usage})
    logger.info("Market: %s researched (%d competitors, $%.2f)", opportunity_id, len(intel["competitors"]),
                spent.usage.get("cost") or 0)
    return {"opportunity_id": opportunity_id, "status": "ready"}


def queue_build(opportunity_id: str, organization_id: str) -> None:
    get_market_store().mark_building(organization_id, opportunity_id)
    build_market_task.delay(opportunity_id, organization_id)
