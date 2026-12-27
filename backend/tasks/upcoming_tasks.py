"""Upcoming bids — the weekly scan for contracts that are about to end.

    the company's own past awards (once, refreshed every quarter)
      -> contracts ending in the next 24 months at the agencies it sells to, in its NAICS codes
      -> a shortlist, with each one's office and set-aside looked up
      -> open early notices from the same office (two signals = likely recompete)
      -> a fit score from 1 to 5 with one sentence on why

Everything it reads is public (USAspending.gov, no key). It writes only to its own two
collections: nothing lands in the pipeline and nothing is sent.
"""
from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from agent import upcoming_agent as fit
from agent.company_profile import _org
from app.worker import celery_app
from client.upcoming_store import get_upcoming_store
from utils import usaspending

logger = logging.getLogger(__name__)

WINDOW_DAYS = 730                       # "the next 24 months"
PROFILE_MAX_AGE = timedelta(days=90)    # "do this once, then again every quarter"
PAST_WITH_OFFICE = 40                   # past awards whose office is looked up
_FAILED = "The scan could not finish. Please try again in a few minutes."


def _settings(organization_id: str) -> dict:
    return (((_org(organization_id) or {}).get("settings") or {}).get("upcoming") or {})


def _details(rows: list[dict]) -> None:
    """Add office, set-aside and the rest to each row. A lookup that fails leaves them empty."""
    def one(r: dict) -> None:
        try:
            r.update(usaspending.award_detail(r["key"]))
        except Exception:  # noqa: BLE001 — a row without its office is still a row
            logger.warning("Upcoming: no detail for %s", r.get("award_id"), exc_info=True)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(one, rows))


def refresh_profile(organization_id: str, uei: str, force: bool = False) -> list[dict]:
    """The company's own past awards, from the store when fresh, else from USAspending."""
    store = get_upcoming_store()
    saved = store.profile(organization_id)
    built = saved.get("built_at")
    if built and built.tzinfo is None:
        built = built.replace(tzinfo=timezone.utc)
    fresh = built and datetime.now(timezone.utc) - built < PROFILE_MAX_AGE and saved.get("uei") == uei
    # A copy saved before vehicles were recorded has no way to answer "do we hold this vehicle".
    fresh = fresh and all("vehicle_key" in a for a in (saved.get("past_awards") or [])[:1])
    if fresh and not force:
        return saved.get("past_awards") or []
    past = usaspending.past_awards(uei)
    _details(past[:PAST_WITH_OFFICE])
    store.save_profile(organization_id, {"past_awards": past, "uei": uei,
                                         "built_at": datetime.now(timezone.utc)})
    return past


def annotate_vehicles(organization_id: str, rows: list[dict], past: list[dict]) -> None:
    """Say, for each contract ordered under a vehicle, which vehicle it is and whether the
    company holds it. One lookup per distinct vehicle, remembered between scans."""
    from agent import pursuit

    store = get_upcoming_store()
    known: dict[str, dict] = dict(store.profile(organization_id).get("vehicles") or {})
    wanted = {r.get("vehicle_key") for r in rows + past if r.get("vehicle_key")} - set(known)

    def one(key: str) -> tuple[str, dict | None]:
        try:
            return key, usaspending.vehicle_detail(key)
        except Exception:  # noqa: BLE001 — an unknown vehicle is reported as unknown
            logger.warning("Upcoming: no vehicle record for %s", key, exc_info=True)
            return key, None

    if wanted:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for key, detail in pool.map(one, sorted(wanted)):
                if detail:
                    known[key] = detail
        store.save_profile(organization_id, {"vehicles": known})
    held = pursuit.held_vehicles(past, known)
    for r in rows:
        r["vehicle_info"] = pursuit.vehicle_info(r, known, held)


def _early_notices(organization_id: str) -> list[dict]:
    from client.crm_store import get_crm_store

    types = ["Sources Sought", "Special Notice", "Presolicitation"]
    return list(get_crm_store().opps.find(
        {"organization_id": organization_id, "opp_type": {"$in": types}},
        {"title": 1, "opp_type": 1, "agency": 1, "notice_id": 1, "response_deadline": 1}))


def _triage(organization_id: str, rows: list[dict], past: list[dict]) -> str | None:
    """First pass over the candidates: sets `triage` (1 to 5) on each. A batch that fails is
    left unranked, so its contracts fall to the bottom of the shortlist."""
    from utils.ai_errors import out_of_credits

    batches = [rows[i:i + fit.TRIAGE_BATCH] for i in range(0, len(rows), fit.TRIAGE_BATCH)]
    note: str | None = None

    def one(batch: list[dict]) -> None:
        nonlocal note
        try:
            got = fit.triage_batch(organization_id, batch, past)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Upcoming: a first-pass batch failed", exc_info=True)
            got = {}
            note = ("The AI account is out of credit, so the list is ranked by contract codes only."
                    if out_of_credits(exc) else "Part of the list is ranked by contract codes only.")
        for i, r in enumerate(batch, start=1):
            r["triage"] = got.get(i)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(one, batches))
    return note


def _score(organization_id: str, rows: list[dict], past: list[dict]) -> str | None:
    """Score the shortlist in batches. Returns a sentence when some could not be scored."""
    from utils.ai_errors import out_of_credits

    batches = [rows[i:i + fit.BATCH] for i in range(0, len(rows), fit.BATCH)]
    note: str | None = None

    def one(batch: list[dict]) -> None:
        nonlocal note
        try:
            fit.apply_scores(batch, fit.score_batch(organization_id, batch, past))
        except Exception as exc:  # noqa: BLE001 — unscored rows are shown as unscored
            logger.warning("Upcoming: a batch could not be scored", exc_info=True)
            fit.apply_scores(batch, {})
            note = ("Some contracts could not be scored because the AI account is out of credit."
                    if out_of_credits(exc) else "Some contracts could not be scored. Scan again to retry.")

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(one, batches))
    return note


def scan(organization_id: str) -> dict:
    """One full scan for one company. The caller has already marked it as running."""
    from tasks.sam_radar_tasks import _org_naics  # lazy: both modules import the worker

    store = get_upcoming_store()
    org = _org(organization_id) or {}
    uei = (org.get("uei") or "").strip()
    naics = _org_naics(organization_id)
    if not uei or not naics:
        store.end_scan(organization_id, "failed",
                       "Add the company's UEI in Settings first. It is how past awards and NAICS codes are found.")
        return {"skipped": "no UEI or NAICS"}

    store.scan_step(organization_id, "Reading the company's past awards")
    past = refresh_profile(organization_id, uei)
    cfg = _settings(organization_id)
    agencies = fit.target_agencies(past, cfg)
    size = fit.size_range(past, cfg)
    if not agencies:
        store.end_scan(organization_id, "failed",
                       "No agencies to watch yet. The company has no past awards on USAspending, "
                       "so name the agencies it sells to.")
        return {"skipped": "no agencies"}

    today = date.today()
    found: dict[str, dict] = {}
    skipped: list[str] = []
    store.scan_step(organization_id, "Finding contracts ending at " + ", ".join(agencies))

    def read(agency: str) -> list[dict]:
        try:
            return list(usaspending.expiring(naics, agency, today, today + timedelta(days=WINDOW_DAYS),
                                             size["min"], size["max"] * fit.STRETCH))
        except Exception:  # noqa: BLE001 — one unknown agency name must not lose the others
            logger.warning("Upcoming: could not read %s", agency, exc_info=True)
            skipped.append(agency)
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        for rows in pool.map(read, agencies):
            for r in rows:
                if r.get("key"):
                    found.setdefault(r["key"], r)

    ours = [r for r in found.values() if fit.is_ours(r, uei)]
    others = [r for r in found.values() if not fit.is_ours(r, uei)]
    pool_ = fit.candidates(others, past, size)
    store.scan_step(organization_id, f"Reading {len(pool_)} of {len(found)} contracts for the kind of work")
    triage_note = _triage(organization_id, pool_, past)
    picked = fit.shortlist(pool_, size)

    store.scan_step(organization_id, f"Looking up the office for {len(picked) + len(ours)} contracts")
    _details(picked + ours)
    annotate_vehicles(organization_id, picked + ours, past)
    offices = {(a.get("office") or "").lower() for a in past if a.get("office")}
    notices = _early_notices(organization_id)
    for r in picked + ours:
        r["ours"] = r in ours
        r["same_office"] = bool(r.get("office")) and r["office"].lower() in offices
        r["size_fit"] = fit.size_fit(r, size)
        r["signals"] = fit.office_signals(r.get("office"), notices, today.isoformat())
        r["likely_recompete"] = bool(r["signals"])   # a contract ending + an open notice = two

    store.scan_step(organization_id, f"Scoring {len(picked)} contracts for fit")
    note = _score(organization_id, picked, past)
    for r in ours:
        r.update(score=None, missing=None,
                 why="You hold this contract. It ends inside the window, so its recompete is yours to defend.")

    store.save_profile(organization_id, {"agencies": agencies, "size": size, "naics": sorted(set(naics))})
    store.replace(organization_id, picked + ours, uuid.uuid4().hex)
    store.refresh_pursued(organization_id, picked + ours)
    note = " ".join(x for x in [triage_note, note] if x) or None
    counts = {"found": len(found), "read": len(pool_), "shown": len(picked) + len(ours), "ours": len(ours),
              "likely_recompete": sum(1 for r in picked + ours if r["likely_recompete"]),
              "agencies_skipped": skipped}
    if skipped:
        note = " ".join(x for x in [note, "Not recognised by USAspending: " + ", ".join(skipped) + "."] if x)
    store.end_scan(organization_id, "done", note, counts)
    logger.info("Upcoming org %s: %s", organization_id, counts)
    return counts


@celery_app.task(name="upcoming.scan_org")
def scan_org(organization_id: str) -> dict:
    try:
        return scan(organization_id)
    except Exception:  # noqa: BLE001 — the reason goes to the log, a plain sentence to the screen
        logger.exception("Upcoming scan failed for org %s", organization_id)
        get_upcoming_store().end_scan(organization_id, "failed", _FAILED)
        return {"failed": True}


@celery_app.task(name="upcoming.weekly")
def weekly() -> dict:
    """Beat entrypoint, once a week: every company with a UEI whose admin turned the weekly scan
    on (Organisation settings). It is off by default, because each scan spends AI credit on fit
    scores. "Scan now" (the router's own call to `scan_org`) doesn't come through here, so a
    person can always scan by hand."""
    from auth.database import get_mongodb_client
    from utils.org_settings import org_settings

    db = get_mongodb_client().get_database()
    started = skipped = 0
    for org in db["organizations"].find({"uei": {"$nin": [None, ""]}}, {"_id": 1}):
        oid = str(org["_id"])
        if not org_settings(oid)["upcoming_weekly"]["enabled"]:
            skipped += 1
            continue
        if get_upcoming_store().begin_scan(oid):
            scan_org.delay(oid)
            started += 1
    logger.info("Upcoming weekly: started %d, skipped %d with the weekly scan off", started, skipped)
    return {"started": started, "skipped_off": skipped}


@celery_app.task(name="upcoming.check_pursuits")
def check_pursuits() -> dict:
    """Beat entrypoint: every contract being pursued, checked once a day for its re-bid (a new
    notice from its office, an extension, a new contract for the same work)."""
    from client import pursuit_service as svc

    store = get_upcoming_store()
    checked = 0
    orgs: set[str] = set()
    for p in store.pursuits.find({"status": "pursuing"}, {"organization_id": 1, "key": 1}):
        try:
            svc.run_check(p["organization_id"], p["key"])
            checked += 1
            orgs.add(p["organization_id"])
        except Exception:  # noqa: BLE001 — one pursuit's failure must not stop the rest
            logger.exception("Upcoming: the re-bid check failed for %s", p.get("key"))
    for org in orgs:
        try:
            svc.plan_cards(org)
        except Exception:  # noqa: BLE001
            logger.exception("Upcoming: could not refresh pursuit cards for org %s", org)
    return {"checked": checked}
