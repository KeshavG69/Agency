"""Celery tasks for the Analyst Agent.

- analyze_opportunity_task: runs ONE agent over ONE opportunity and writes the
  verdict (+ call/follow-up) back to the CRM store.
- run_analyst_batch: fetches every unanalyzed opportunity and fans them out as
  a group of analyze_opportunity_task's. Concurrency (the "15 at a time") is
  enforced by the worker:  --pool=threads --concurrency=15
"""
import logging

from celery import group

from agent.analyst_agent import analyze_opportunity
from app.settings import settings
from app.worker import celery_app
from client.crm_store import get_crm_store
from client.events_store import record_event

logger = logging.getLogger(__name__)


SAM_GOV = "sam.gov"


def sam_paused(opp: dict, requested: bool) -> bool:
    """A SAM.gov notice nobody asked about, while the daily scan is switched off. Its Analyst
    run waits until a person asks for it or the switch is turned back on."""
    return (not requested and opp.get("source") == SAM_GOV
            and not settings.SAM_DAILY_SCAN_ENABLED)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=15)
def analyze_opportunity_task(self, opp: dict, requested: bool = False) -> dict:
    """Analyze one opportunity and write the verdict back to the CRM.

    `opp` is a canonical opportunity document (snake_case) straight from Mongo —
    the agent reads it directly, no mapping needed. `requested` = a person asked for this
    run; it then goes ahead even while the SAM.gov switch is off.
    """
    if sam_paused(opp, requested):  # includes runs queued before the switch went off
        return {"id": opp.get("id"), "skipped": "SAM_DAILY_SCAN_ENABLED is off"}
    crm = get_crm_store()
    # Jev's first look: a new notice with no real chance of a bid is set aside here for a
    # fraction of a cent, and the Analyst is kept for the ones worth its reasoning.
    from agent import first_pass

    quick = first_pass.first_look(opp) if first_pass.applies(opp, requested) else None
    try:
        verdict = quick or analyze_opportunity(opp)
        # A No-Bid on a "blocker" the company's own files answer (a clearance its proposals state)
        # is a wrong No-Bid: check them, and if they settle it, judge once more with that fact.
        if not quick and verdict.bid_decision == "No-Bid" and opp.get("organization_id"):
            from agent.blocker_check import disproved_blockers

            evidence = disproved_blockers(str(opp["organization_id"]), verdict)
            if evidence:
                verdict = analyze_opportunity({**opp, "company_evidence": evidence})
    except Exception as exc:  # transient LLM / network errors -> retry
        logger.warning("Analyst failed for %s: %s", opp.get("id"), exc)
        from utils.ai_errors import OUT_OF_CREDITS, out_of_credits

        if out_of_credits(exc):  # retrying burns nothing but time: a person has to add credits
            if opp.get("id") and opp.get("organization_id"):
                crm.set_ingesting(opp["id"], opp["organization_id"], False, error=OUT_OF_CREDITS)
            return {"id": opp.get("id"), "skipped": "out of AI credits"}
        if self.request.retries >= self.max_retries:
            # apply_verdict (which clears the ingest flag) will never run — clear it here so a
            # manual opp whose analysis permanently failed exits "Ingesting". No-op for the rest
            # of the batch (only the manual opp has ingesting=true).
            if opp.get("id") and opp.get("organization_id"):
                # Plain text only: this field is sent to the browser. The raw error is logged above.
                crm.set_ingesting(opp["id"], opp["organization_id"], False,
                                  error="The analysis failed. Try analysing it again.")
            raise
        raise self.retry(exc=exc)

    human_owned = crm.apply_verdict(opp["id"], verdict,
                                    by=first_pass.FIRST_PASS if quick else "analyst")

    # A bid we'd pursue may have documents SAM.gov doesn't post (CUI, by request). Find them now
    # and draft the request, so the rep isn't writing a white paper from the attachments alone.
    if verdict.bid_decision == "Bid" and opp.get("source") == "sam.gov" and opp.get("organization_id"):
        from agent.restricted_docs import check_opportunity  # lazy: keeps worker start-up light

        check_opportunity(str(opp["id"]), str(opp["organization_id"]))

    name = opp.get("title") or "opportunity"
    # A pursuit whose decision a rep made by hand is theirs to run: the Analyst refreshes its
    # analysis but does not create calls or "Revisit" tasks on it, and does not schedule a
    # re-check whose only purpose is to re-decide what a human already decided.
    if human_owned:
        pass
    elif verdict.bid_decision == "Bid" and verdict.call_action:
        crm.create_call(
            opp["id"],
            name=f"Call: {name}",
            talking_point=verdict.call_action.talking_point,
        )
    elif verdict.bid_decision == "Watch" and not quick:
        # (A first-look Watch is re-checked by the system, below, but is not worth a card.)
        crm.create_task(opp["id"], name=f"Revisit: {name}", description=verdict.rationale)

    # Keep the reasoning, not just the verdict. A No-Bid is recorded as ok=False so the
    # trail can show WHY we walked away — the question a rep actually asks later.
    record_event(
        str(opp.get("organization_id") or ""), "analyst", "opportunity", str(opp["id"]),
        (f"Analysis refreshed — the rep's decision stands (Analyst would say {verdict.bid_decision})"
         if human_owned else f"{verdict.bid_decision} — priority {verdict.priority_score}"
         + (" (first look)" if quick else "")),
        verdict.rationale, ok=verdict.bid_decision != "No-Bid",
    )

    if not human_owned:
        _schedule_recheck(opp, verdict)
    # A verdict is what turns an opportunity into somebody's task, so refresh the day's plan.
    # Debounced org-wide, so a 300-opportunity batch buys exactly one sweep, not 300.
    if opp.get("organization_id"):
        from tasks.action_plan_tasks import request_replan  # lazy: avoid an import cycle

        request_replan(str(opp["organization_id"]))
    return {"id": opp["id"], "decision": verdict.bid_decision, "priority": verdict.priority_score,
            "by": first_pass.FIRST_PASS if quick else "analyst"}


def _schedule_recheck(opp: dict, verdict) -> None:  # noqa: ANN001
    """Put a deferred opportunity back on the agent to-do list with a date and a reason.

    The `Revisit:` card above is for a human to find. This is for the system to act on:
    without it a "Watch" is a dead end — an early-stage notice that becomes a real
    solicitation next month is simply never looked at again, because nothing re-reads
    cards. Best-effort: a scheduling miss must never lose the verdict we just wrote.
    """
    days = getattr(verdict, "recheck_after_days", None)
    org = str(opp.get("organization_id") or "")
    if not days or not org or not opp.get("id"):
        return
    try:
        from datetime import datetime, timedelta, timezone

        from client.task_store import PRIORITY, get_task_store

        get_task_store().enqueue(
            org, "recheck_opportunity", "opportunity", str(opp["id"]),
            getattr(verdict, "recheck_reason", None) or "scheduled re-judgement",
            priority=PRIORITY["recheck"], budget=4,
            due_at=datetime.now(timezone.utc) + timedelta(days=int(days)),
            cooldown_days=0,  # a recheck is MEANT to recur
        )
        logger.info("Recheck scheduled for %s in %d days", opp["id"], days)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not schedule recheck for %s: %s", opp.get("id"), exc)


@celery_app.task
def run_analyst_batch(organization_id: str, requested: bool = False) -> dict:
    """Fan out one analyze task per unanalyzed opportunity IN ONE ORG. `requested` = a person
    pressed "Run analyst"; otherwise SAM.gov notices wait while the daily scan is off."""
    crm = get_crm_store()
    opps = [o for o in crm.list_unanalyzed_opportunities(organization_id)
            if not sam_paused(o, requested)]
    if not opps:
        return {"dispatched": 0}
    group(analyze_opportunity_task.s(o, requested) for o in opps).apply_async()
    logger.info("Dispatched %d analyst tasks for org %s", len(opps), organization_id)
    return {"dispatched": len(opps)}
