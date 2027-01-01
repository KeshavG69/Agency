"""SAM.gov Entity Management API — fetch a company's registration by UEI.

Given an org's UEI (SAM.gov Unique Entity ID), pull the public entity record:
legal name, CAGE code, registration status, address, and NAICS codes — so the
Organisation settings can auto-fill company details. Needs a free api.data.gov /
SAM.gov API key (settings.SAM_GOV_API_KEY).
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import httpx
import redis

from app.settings import settings
from models.opportunity import Opportunity

logger = logging.getLogger(__name__)

_redis: redis.Redis | None = None
# v2: entries now expire. Under the first key they were kept forever, so a registration the
# company renewed went on showing (and being written into proposals with) its old expiry date.
_CACHE_KEY = "samgov:entity:v2:{uei}"
_CACHE_SECONDS = 7 * 24 * 3600

_KEY_IN_TEXT = re.compile(r"(api_key=)[^&\s'\"]+", re.I)


def _key_header() -> dict:
    """The key goes in a header, never the query string: a URL ends up in error messages and
    request logs, a header doesn't."""
    return {"X-Api-Key": settings.SAM_GOV_API_KEY}


def _safe_error(exc: Exception) -> str:
    """An error worth showing a person. httpx puts the full request URL in its messages, and the
    URL carries our API key — so a status error becomes a plain sentence, and any other text has
    the key cut out before it is logged or shown."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in (401, 403):
            return f"SAM.gov rejected the API key ({code}). Check SAM_GOV_API_KEY — SAM.gov keys expire."
        if code == 429:
            return "SAM.gov's rate limit was hit (429). Try again later."
        return f"SAM.gov answered with an error ({code})."
    text = _KEY_IN_TEXT.sub(r"\1[hidden]", str(exc))
    if settings.SAM_GOV_API_KEY:
        text = text.replace(settings.SAM_GOV_API_KEY, "[hidden]")
    return text


def _redis_client() -> redis.Redis:
    global _redis
    if _redis is None:
        # from_url honours auth in REDIS_URL (Railway etc.); falls back to HOST/PORT locally.
        _redis = redis.Redis.from_url(f"{settings.redis_base_url}/0", decode_responses=True)
    return _redis


_FAIL_KEY = "samgov:entity-failed:{uei}"
_FAIL_SECONDS = 15 * 60


def entity_cached(uei: str) -> dict | None:
    """SAM.gov entity for a UEI, cached in Redis for a week.

    Re-fetches from SAM.gov on a cache miss, after a week, or after `invalidate_entity()`.
    This is what the agents read (so a profile lookup is a single Redis GET).
    """
    uei = (uei or "").strip().upper()
    if not uei:
        return None
    key = _CACHE_KEY.format(uei=uei)
    try:
        hit = _redis_client().get(key)
        if hit is not None:
            return json.loads(hit)
    except Exception as exc:  # noqa: BLE001 — redis down: fall through to a live fetch
        logger.warning("redis get failed (%s); fetching SAM.gov live", exc)
    # A lookup that just failed (expired key, SAM.gov down) fails again at once for a while,
    # instead of waiting on SAM.gov every time: one paragraph edit looked the company up twice
    # and spent two minutes on it (2026-12-03). Callers fall back to the saved details.
    failed = _FAIL_KEY.format(uei=uei)
    try:
        why = _redis_client().get(failed)
        if why is not None:
            raise RuntimeError(why.decode() if isinstance(why, bytes) else str(why))
    except RuntimeError:
        raise
    except Exception:  # noqa: BLE001 — redis down: just try SAM.gov
        pass
    try:
        details = fetch_entity(uei)  # raises RuntimeError if no API key
    except RuntimeError as exc:
        try:
            _redis_client().set(failed, str(exc), ex=_FAIL_SECONDS)
        except Exception:  # noqa: BLE001
            pass
        raise
    try:
        _redis_client().set(key, json.dumps(details), ex=_CACHE_SECONDS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis set failed: %s", exc)
    return details


def entity_peek(uei: str) -> dict | None:
    """The cached entity if there is one, never a call to SAM.gov: for a page load, which must
    not wait on it."""
    uei = (uei or "").strip().upper()
    if not uei:
        return None
    try:
        hit = _redis_client().get(_CACHE_KEY.format(uei=uei))
        return json.loads(hit) if hit is not None else None
    except Exception:  # noqa: BLE001
        return None


def invalidate_entity(uei: str) -> None:
    """Drop a UEI's cached SAM.gov entity so the next fetch is fresh (called on Save)."""
    uei = (uei or "").strip().upper()
    if not uei:
        return
    try:
        _redis_client().delete(_CACHE_KEY.format(uei=uei), _FAIL_KEY.format(uei=uei))
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis delete failed: %s", exc)


def search_entities(name: str, limit: int = 5) -> list[dict]:
    """Companies registered on SAM.gov whose legal name matches `name`, for a person to pick the
    right one from: [{uei, legal_business_name, cage_code, city, state, registration_status}].
    Two companies can share a name, so a name alone never settles which one it is. Raises
    RuntimeError when there is no API key or SAM.gov cannot be reached."""
    name = (name or "").strip()
    if not name:
        return []
    if not settings.SAM_GOV_API_KEY:
        raise RuntimeError("SAM_GOV_API_KEY is not configured.")
    url = f"{settings.SAM_GOV_BASE_URL}/entity-information/v3/entities"
    params = {"legalBusinessName": name, "registrationStatus": "A", "includeSections": "entityRegistration,coreData"}
    try:
        resp = httpx.get(url, params=params, headers=_key_header(), timeout=20.0)
        resp.raise_for_status()
        records = resp.json().get("entityData") or []
    except Exception as exc:  # noqa: BLE001
        reason = _safe_error(exc)
        logger.warning("SAM.gov name search failed: %s", reason)
        raise RuntimeError(reason) from None
    out = []
    for e in records[:limit]:
        reg = e.get("entityRegistration") or {}
        addr = (e.get("coreData") or {}).get("physicalAddress") or {}
        if reg.get("ueiSAM"):
            out.append({"uei": reg["ueiSAM"], "legal_business_name": reg.get("legalBusinessName"),
                        "cage_code": reg.get("cageCode"), "city": addr.get("city"),
                        "state": addr.get("stateOrProvinceCode"),
                        "registration_status": reg.get("registrationStatus")})
    return out


def fetch_entity(uei: str) -> dict | None:
    """Look up one entity by UEI. Returns normalized company details, or None if not
    found. Raises RuntimeError if no API key is configured or the request fails."""
    uei = (uei or "").strip().upper()
    if not uei:
        return None
    if not settings.SAM_GOV_API_KEY:
        raise RuntimeError(
            "SAM_GOV_API_KEY is not configured — add a free SAM.gov / api.data.gov key "
            "to fetch entity details."
        )

    url = f"{settings.SAM_GOV_BASE_URL}/entity-information/v3/entities"
    params = {
        "ueiSAM": uei,
        "includeSections": "entityRegistration,coreData,assertions",
    }
    try:
        resp = httpx.get(url, params=params, headers=_key_header(), timeout=20.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        reason = _safe_error(exc)
        logger.warning("SAM.gov lookup failed for %s: %s", uei, reason)
        raise RuntimeError(reason) from None  # the Organisation page adds "SAM.gov lookup failed:"

    records = data.get("entityData") or []
    if not records:
        return None
    e = records[0]
    reg = e.get("entityRegistration") or {}
    core = e.get("coreData") or {}
    addr = core.get("physicalAddress") or {}
    naics_list = ((e.get("assertions") or {}).get("goodsAndServices") or {}).get("naicsList") or []
    naics = [n.get("naicsCode") for n in naics_list if n.get("naicsCode")]
    # Socioeconomic / business types (WOSB, EDWOSB, 8(a), SDVOSB, HUBZone, …) — the
    # set-aside eligibility the Analyst judges fit against.
    biz = core.get("businessTypes") or {}
    business_types = [
        t.get("businessTypeDesc") for t in (biz.get("businessTypeList") or []) if t.get("businessTypeDesc")
    ] + [
        t.get("sbaBusinessTypeDesc") for t in (biz.get("sbaBusinessTypeList") or []) if t.get("sbaBusinessTypeDesc")
    ]

    return {
        "uei": reg.get("ueiSAM") or uei,
        "legal_business_name": reg.get("legalBusinessName"),
        "cage_code": reg.get("cageCode"),
        "registration_status": reg.get("registrationStatus"),
        "registration_expiration": reg.get("registrationExpirationDate"),
        "physical_address": {
            "line1": addr.get("addressLine1"),
            "city": addr.get("city"),
            "state": addr.get("stateOrProvinceCode"),
            "zip": addr.get("zipCode"),
            "country": addr.get("countryCode"),
        },
        "entity_url": (core.get("entityInformation") or {}).get("entityURL"),
        "naics": naics,
        "business_types": list(dict.fromkeys(business_types)),  # de-duped, ordered
    }


# ---------------------------------------------------------------------------
# Opportunity search — SAM.gov Get Opportunities Public API v2.
# The org's NAICS codes are the filter: for each, pull recently-posted notices.
# SAM.gov has NO webhooks, so "real-time" = a daily poll (it refreshes ~once a
# day, ~03:30 GMT).
# ---------------------------------------------------------------------------
_OPP_SEARCH_URL = "/opportunities/v2/search"


def _clean_date(s: str | None) -> str | None:
    """SAM.gov dates come as ISO-ish strings; keep just YYYY-MM-DD."""
    return s[:10] if s else None


def _map_opportunity(raw: dict, fallback_naics: str | None = None) -> Opportunity:
    """Map one SAM.gov v2 `opportunitiesData` record onto our canonical Opportunity.

    NOTE: v2's `description` field is a URL (a separate fetch), not text — we leave
    `description` empty and carry the real attachment in `document_url` (parsed
    downstream to ground the Analyst).
    """
    pop = raw.get("placeOfPerformance") or {}
    pop_str = ", ".join(
        p for p in [
            (pop.get("city") or {}).get("name"),
            (pop.get("state") or {}).get("code"),
        ] if p
    ) or None

    poc_name = poc_email = None
    for poc in (raw.get("pointOfContact") or []):
        if poc.get("email"):
            poc_name, poc_email = poc.get("fullName"), poc.get("email")
            break

    resource_links = raw.get("resourceLinks") or []
    agency = (raw.get("fullParentPathName") or "").replace(".", " › ").strip() or None
    award = raw.get("award") or {}

    return Opportunity(
        title=raw.get("title") or "(untitled SAM.gov notice)",
        solicitation_number=raw.get("solicitationNumber"),
        notice_id=raw.get("noticeId"),
        agency=agency,
        naics=raw.get("naicsCode") or fallback_naics,
        psc_code=raw.get("classificationCode"),
        place_of_performance=pop_str,
        set_aside=raw.get("typeOfSetAsideDescription") or raw.get("typeOfSetAside"),
        opp_type=raw.get("type"),
        posted_date=_clean_date(raw.get("postedDate")),
        response_deadline=_clean_date(raw.get("responseDeadLine")),
        estimated_value=(float(award["amount"]) if str(award.get("amount") or "").strip()
                         .replace(".", "", 1).isdigit() else None),
        poc_name=poc_name,
        poc_email=poc_email,
        link=raw.get("uiLink"),
        document_url=resource_links[0] if resource_links else None,
        source="sam.gov",
        extra={
            "description_url": raw.get("description"),
            "resource_links": resource_links,
            "base_type": raw.get("baseType"),
            "active": raw.get("active"),
        },
    )


def search_opportunities(
    naics_codes: list[str],
    posted_from: str | None = None,
    posted_to: str | None = None,
    max_per_naics: int = 100,
    lookback_days: int = 1,
) -> list[Opportunity]:
    """Pull recently-posted SAM.gov notices for a set of NAICS codes (deduped by notice_id).

    `ncode` is single-valued, so we fan out one request per NAICS code. Dates default to
    a `lookback_days` window ending today (mm/dd/yyyy, as the API expects). One bad NAICS
    or a rate-limit (429) is logged and skipped — it never sinks the whole scan.
    """
    if not settings.SAM_GOV_API_KEY:
        raise RuntimeError(
            "SAM_GOV_API_KEY is not configured — add a SAM.gov / api.data.gov key to "
            "pull opportunities."
        )
    today = _utc_today()
    pf = posted_from or (today - timedelta(days=lookback_days)).strftime("%m/%d/%Y")
    pt = posted_to or today.strftime("%m/%d/%Y")
    url = f"{settings.SAM_GOV_BASE_URL}{_OPP_SEARCH_URL}"

    seen: dict[str, Opportunity] = {}
    for code in dict.fromkeys(c for c in naics_codes if c):  # de-dupe, keep order
        params = {
            "postedFrom": pf,
            "postedTo": pt,
            "ncode": code,
            "limit": min(max_per_naics, 1000),
            "offset": 0,
        }
        try:
            resp = httpx.get(url, params=params, headers=_key_header(), timeout=30.0)
            if resp.status_code == 429:
                logger.warning("SAM.gov rate limit hit (429) at NAICS %s — stopping scan", code)
                break
            resp.raise_for_status()
            records = resp.json().get("opportunitiesData") or []
        except Exception as exc:  # noqa: BLE001 — one NAICS failing must not sink the scan
            logger.warning("SAM.gov opportunity search failed for NAICS %s: %s", code, _safe_error(exc))
            continue
        for raw in records:
            nid = raw.get("noticeId")
            if nid and nid not in seen:
                seen[nid] = _map_opportunity(raw, fallback_naics=code)
    logger.info(
        "SAM.gov: %d unique opportunities across %d NAICS (%s–%s)",
        len(seen), len(set(naics_codes)), pf, pt,
    )
    return list(seen.values())


# ---------------------------------------------------------------------------
# Bulk daily CSV — "pull once". SAM.gov publishes the full Contract Opportunities
# feed as one CSV (~217 MB) refreshed daily, with NO api_key and NO quota. One
# download covers every NAICS and every org, so we use it for the scan instead of
# fanning out a keyed API call per NAICS (which burns the 1000/day budget + 429s).
# Cached per-day on local disk so the daily scan + any on-demand pulls reuse it.
# ---------------------------------------------------------------------------
SAMGOV_BULK_CSV_URL = (
    "https://falextracts.s3.amazonaws.com/Contract%20Opportunities/datagov/"
    "ContractOpportunitiesFullCSV.csv"
)
_BULK_DOWNLOAD_TIMEOUT = 600.0  # 10 min — large download
_BULK_MIN_BYTES = 1_000_000     # a valid file is way bigger; guards against truncated cache

# Notice types whose outcome is ALREADY DECIDED — there is nothing left to bid on, so they
# never enter the pipeline and never cost an Analyst run.
#   Award Notice  — someone else already won it.
#   Justification — a J&A: the agency is explaining why it is NOT competing the work.
#   Consolidate/(Substantially) Bundle — a bundling determination, not a solicitation.
#
# Measured on live data before this filter existed: 1,488 Award Notices had been through the
# Analyst, and it had recommended "Bid" on 10 contracts that were already awarded. On a normal
# day this drops ~24% of notices (yesterday: 4 of 17).
#
# Special Notice is deliberately KEPT: it is a mixed bag (industry days and RFIs have real
# early-capture value, even though some are intent-to-sole-source), so the Analyst judges it
# rather than a hard rule discarding it.
NON_BIDDABLE_TYPES = frozenset({
    "award notice",
    "justification",
    "consolidate/(substantially) bundle",
})

# SECOND NET — the TYPE field is not sufficient on its own.
#
# An agency announcing it has already chosen a vendor files that as a **Special Notice**, not
# an Award Notice: "Notice of Intent to Sole Source Chenega Enterprise Systems". The award is
# decided; there is nothing to compete for. Type-only filtering let those straight through —
# 2 of 13 notices on 2026-08-08 were exactly this.
#
# So the title is checked too, across EVERY type (a Solicitation titled "Intent to Award"
# would be caught as well). Anchored on the distinctive phrases only: a notice that merely
# mentions competition or discusses sole-source policy in its body is untouched, because this
# matches the TITLE, not the description.
# Widened after testing a SECOND day (2026-08-07): the first pass was tuned to one day's
# phrasings and leaked three real ones — "Sole Source Resources Planning…", "Notice of Intent
# to Single Source to AB SCIEX LLC", "INTENT TO SOLICIT ONLY ONE SOURCE". Agencies word this
# many ways, so match the CONCEPT (one pre-chosen source) rather than a fixed phrase.
#
# "Brand Name Only" is deliberately NOT here: a brand-name requirement still gets competed
# among resellers of that brand, so it is a real opportunity.
#
# Accepted trade-off: a genuinely competitive notice whose TITLE contains "sole source"
# (e.g. "Competitive follow-on to sole source contract N00024") would be dropped. That is
# rare, and showing an already-decided award is the worse failure here.
_DECIDED_TITLE_RE = re.compile(
    r"sole.?source"
    r"|single.?source"
    r"|only one (responsible )?source"
    r"|intent to (award|solicit)"
    r"|notice of award",
    re.IGNORECASE,
)


def _is_biddable(notice_type: str | None, title: str | None = None) -> bool:
    """False when the outcome is already decided — by notice TYPE or by an award-intent TITLE.

    Deliberately conservative in the other direction: an unrecognised type is treated as
    biddable, so a new SAM.gov notice type surfaces for a human to judge rather than being
    silently dropped.
    """
    if (notice_type or "").strip().lower() in NON_BIDDABLE_TYPES:
        return False
    return not _DECIDED_TITLE_RE.search(title or "")


def _csv_row_to_opportunity(row: dict) -> Opportunity:
    """Map one bulk-CSV row → our canonical Opportunity. Unlike the v2 API, the CSV
    carries real `Description` TEXT (not a URL), which grounds the Analyst directly."""
    agency = " › ".join(
        p for p in [
            (row.get("Department/Ind.Agency") or "").strip(),
            (row.get("Sub-Tier") or "").strip(),
            (row.get("Office") or "").strip(),
        ] if p
    ) or None
    pop = ", ".join(
        p for p in [(row.get("PopCity") or "").strip(), (row.get("PopState") or "").strip()] if p
    ) or None
    award_amt = (row.get("Award$") or "").strip().replace("$", "").replace(",", "")

    return Opportunity(
        title=(row.get("Title") or "").strip() or "(untitled SAM.gov notice)",
        solicitation_number=(row.get("Sol#") or "").strip() or None,
        notice_id=(row.get("NoticeId") or "").strip() or None,
        agency=agency,
        naics=(row.get("NaicsCode") or "").strip() or None,
        psc_code=(row.get("ClassificationCode") or "").strip() or None,
        place_of_performance=pop,
        set_aside=(row.get("SetASide") or "").strip() or None,
        opp_type=(row.get("Type") or "").strip() or None,
        posted_date=_clean_date(row.get("PostedDate")),
        response_deadline=_clean_date(row.get("ResponseDeadLine")),
        estimated_value=float(award_amt) if award_amt.replace(".", "", 1).isdigit() else None,
        poc_name=(row.get("PrimaryContactFullname") or "").strip() or None,
        poc_email=(row.get("PrimaryContactEmail") or "").strip() or None,
        description=(row.get("Description") or "").strip() or None,
        link=(row.get("Link") or "").strip() or None,
        source="sam.gov",
        extra={
            "set_aside_code": (row.get("SetASideCode") or "").strip() or None,
            "additional_info_link": (row.get("AdditionalInfoLink") or "").strip() or None,
        },
    )


def download_bulk_csv(force: bool = False) -> str:
    """Download SAM.gov's daily bulk CSV, cached per-day on disk. Returns the path.

    The first caller of the day downloads (~217 MB); later callers (e.g. an on-demand
    pull after the scheduled scan) reuse the same file — so we download at most once/day.
    """
    cache = os.path.join(tempfile.gettempdir(), f"samgov_bulk_{_utc_today().isoformat()}.csv")
    if not force and os.path.exists(cache) and os.path.getsize(cache) >= _BULK_MIN_BYTES:
        logger.info("SAM.gov bulk CSV: reusing today's cached file %s", cache)
        return cache

    # Explicit per-operation timeouts: a stalled read (S3 hiccup) aborts the attempt fast
    # (60s) rather than hanging; the whole download still has a generous ceiling via retries.
    timeout = httpx.Timeout(connect=30.0, read=60.0, write=60.0, pool=30.0)
    tmp = cache + ".part"
    last_exc: Exception | None = None
    for attempt in range(1, 4):  # the big S3 stream occasionally stalls — retry fresh
        total = 0
        try:
            with httpx.stream(
                "GET", SAMGOV_BULK_CSV_URL, timeout=timeout, follow_redirects=True,
                headers={"Accept": "*/*"},
            ) as resp:
                resp.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1 << 16):
                        f.write(chunk)
                        total += len(chunk)
            os.replace(tmp, cache)  # atomic: only a complete download becomes the cache
            logger.info("SAM.gov bulk CSV: downloaded %.1f MB → %s", total / 1024 / 1024, cache)
            _purge_old_bulk_csv(keep=os.path.basename(cache))
            return cache
        except Exception as exc:  # noqa: BLE001 — retry the whole stream on any read/conn error
            last_exc = exc
            logger.warning("SAM.gov bulk CSV: download attempt %d/3 failed (%s)", attempt, exc)
            try:
                os.path.exists(tmp) and os.unlink(tmp)
            except OSError:
                pass
    raise RuntimeError(f"SAM.gov bulk CSV download failed after 3 attempts: {last_exc}")


def _purge_old_bulk_csv(keep: str) -> None:
    """Delete prior days' cached bulk CSVs (each ~217 MB) so temp doesn't fill up."""
    tmpdir = tempfile.gettempdir()
    try:
        for name in os.listdir(tmpdir):
            if name.startswith("samgov_bulk_") and name != keep:
                try:
                    os.unlink(os.path.join(tmpdir, name))
                except OSError:
                    pass
    except OSError:
        pass


def bulk_opportunities_by_naics(
    wanted_naics: set[str], posted_within_days: int = 1, active_only: bool = True,
    open_only: bool = True,
) -> dict[str, list[Opportunity]]:
    """Stream-parse today's bulk CSV ONCE → {naics: [Opportunity, ...]} for the wanted NAICS.

    Filters to the given NAICS set + recently-posted as it streams, so memory stays bounded
    even though the file is huge. One parse serves every org. Rows are dropped when:
      - NAICS not wanted
      - `active_only` and the notice is not Active
      - posted before the `posted_within_days` cutoff
      - `open_only` and the ResponseDeadLine has already passed (still-biddable only) —
        notices with no deadline (e.g. some Sources Sought) are KEPT.
    """
    if not wanted_naics:
        return {}
    path = download_bulk_csv()

    # THE GUARD THIS PIPELINE WAS MISSING. GSA can publish a well-formed but EMPTY
    # export (header line, zero rows) — it downloads with a clean 200 and parses to
    # nothing, which reads downstream as "a quiet day". That is exactly how ingestion
    # sat dead from 2026-07-23 for 16 days. Fail over to the public search API instead,
    # and say so at ERROR level so it is visible rather than inferred.
    if not _csv_has_data_rows(path):
        logger.error(
            "SAM.gov bulk CSV is EMPTY (header-only) — GSA is publishing no rows. "
            "Falling back to the public search API for this run."
        )
        return public_opportunities_by_naics(
            wanted_naics, posted_within_days=posted_within_days, open_only=open_only
        )

    today_iso = _utc_today().isoformat()
    cutoff = _utc_today() - timedelta(days=posted_within_days) if posted_within_days > 0 else None
    buckets: dict[str, list[Opportunity]] = defaultdict(list)
    scanned = kept = expired = decided = 0
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            scanned += 1
            naics = (row.get("NaicsCode") or "").strip()
            if naics not in wanted_naics:
                continue
            if not _is_biddable(row.get("Type"), row.get("Title")):
                decided += 1  # already won / sole-sourced — nothing to bid on
                continue
            if active_only and (row.get("Active") or "").strip().lower() != "yes":
                continue
            if cutoff is not None:
                posted = _clean_date(row.get("PostedDate"))
                if not posted or posted < cutoff.isoformat():
                    continue
            if open_only:
                deadline = _clean_date(row.get("ResponseDeadLine"))
                if deadline and deadline < today_iso:  # response window already closed
                    expired += 1
                    continue
            buckets[naics].append(_csv_row_to_opportunity(row))
            kept += 1
    logger.info(
        "SAM.gov bulk CSV: %d rows scanned, %d kept (%d past-deadline, %d already-decided) "
        "across %d NAICS (last %dd)",
        scanned, kept, expired, decided, len(buckets), posted_within_days,
    )
    return buckets


# ---------------------------------------------------------------------------
# FALLBACK — SAM.gov's own public search API (the one sam.gov's website calls).
#
# WHY THIS EXISTS: on 2026-07-23 GSA's bulk CSV started publishing header-only
# (685 bytes, zero data rows). Our poller downloaded it fine, parsed 0 rows, and
# logged "matched=0" — indistinguishable from a quiet day — so ingestion was dead
# for 16 days before anyone noticed. This is the second tier: same public data,
# no API key, no quota, and it carries fields the keyed v2 API does NOT (real
# description text, set-aside, PSC).
#
# It is UNDOCUMENTED (it backs the public website), so treat it as a fallback,
# never the primary: GSA can change it without notice. The CSV stays first and
# reclaims the job automatically the moment GSA fixes it.
#
# Two calls per opportunity:
#   search  -> id, title, type, dates, description HTML   (1 call per NAICS)
#   detail  -> naics, PSC, set-aside, POC, place of perf. (1 call per KEPT notice)
# Details are fetched only for notices that survive the date/active filters, so a
# daily run is ~31 searches + a few hundred details, not thousands.
# ---------------------------------------------------------------------------
_SGS_SEARCH_URL = "https://sam.gov/api/prod/sgs/v1/search/"
_SGS_DETAIL_URL = "https://sam.gov/api/prod/opps/v2/opportunities/{nid}"
# `Accept: application/hal+json` is REQUIRED — anything else returns 406.
_SGS_HEADERS = {
    "User-Agent": "Collecct/1.0 (govcon BD pipeline; contact via SAM.gov registrant)",
    "Accept": "application/hal+json",
}
_SGS_PAGE_SIZE = 1000          # verified: the API honours size=1000 in one page
_SGS_DETAIL_WORKERS = 6        # polite concurrency against a public .gov service
_SGS_TIMEOUT = httpx.Timeout(connect=15.0, read=45.0, write=15.0, pool=15.0)


def _utc_today() -> date:
    """Today in UTC — NOT the server's local date.

    Every date this module compares is UTC-based: SAM.gov publishes `publishDate` /
    `PostedDate` in UTC, the bulk CSV refreshes at 03:30 GMT, and the beat schedule is
    written in UTC. Using `date.today()` (server-local) silently shifted the recency
    window by a day whenever the worker ran outside UTC — so a box in IST would compute
    "yesterday" ~5.5 hours early and drop notices that were still in range.
    """
    return datetime.now(timezone.utc).date()


def _csv_has_data_rows(path: str) -> bool:
    """True when the bulk CSV holds at least one row BEYOND the header.

    The size guard on the cache is not enough: GSA publishes a well-formed but
    EMPTY export (a clean header line and nothing else), which parses to zero rows
    and looks exactly like a quiet day. This is the check that tells them apart.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
            next(f, None)                     # header
            return next(f, None) is not None  # any data row?
    except OSError:
        return False


def _sgs_search_naics(code: str) -> list[dict]:
    """Every ACTIVE notice for one NAICS, newest first (one page at size=1000)."""
    params = {
        "index": "opp", "mode": "search", "mfe": "opp", "sort": "-modifiedDate",
        "is_active": "true", "page": "0", "size": str(_SGS_PAGE_SIZE), "naics": code,
    }
    resp = httpx.get(_SGS_SEARCH_URL, params=params, headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT)
    resp.raise_for_status()
    return ((resp.json() or {}).get("_embedded") or {}).get("results") or []


def _sgs_detail(notice_id: str) -> dict:
    """The notice's `data2` block — NAICS, PSC, set-aside, POC, place of performance.
    Returns {} on any failure: a detail we cannot fetch costs a few fields, not the notice."""
    try:
        resp = httpx.get(
            _SGS_DETAIL_URL.format(nid=notice_id), headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT
        )
        resp.raise_for_status()
        return (resp.json() or {}).get("data2") or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("SAM.gov detail fetch failed for %s: %s", notice_id, exc)
        return {}


def _sgs_to_opportunity(rec: dict, detail: dict, fallback_naics: str) -> Opportunity:
    """Map one search record + its detail onto our canonical Opportunity."""
    from utils.signature import html_to_text  # description content is HTML

    agency = " › ".join(
        o.get("name") for o in sorted(
            rec.get("organizationHierarchy") or [], key=lambda x: x.get("level") or 0
        ) if o.get("name")
    ) or None

    descs = rec.get("descriptions") or []
    body = " ".join(html_to_text(descs[0].get("content") or "").split()) if descs else ""

    naics_block = (detail.get("naics") or [{}])[0]
    codes = naics_block.get("code") or []
    sol = detail.get("solicitation") or {}
    pocs = detail.get("pointOfContact") or []
    poc = next((p for p in pocs if p.get("email")), pocs[0] if pocs else {})
    pop = detail.get("placeOfPerformance") or {}
    pop_str = ", ".join(
        p for p in [(pop.get("city") or {}).get("name"), (pop.get("state") or {}).get("code")] if p
    ) or None

    return Opportunity(
        title=(rec.get("title") or "").strip() or "(untitled SAM.gov notice)",
        solicitation_number=(rec.get("solicitationNumber") or "").strip() or None,
        notice_id=rec.get("_id"),
        agency=agency,
        naics=(codes[0] if codes else None) or fallback_naics,
        psc_code=detail.get("classificationCode"),
        place_of_performance=pop_str,
        set_aside=sol.get("setAside"),
        opp_type=(rec.get("type") or {}).get("value"),
        posted_date=_clean_date((rec.get("publishDate") or "")[:10]),
        response_deadline=_clean_date((rec.get("responseDate") or "")[:10]),
        poc_name=poc.get("fullName"),
        poc_email=poc.get("email"),
        description=body or None,
        link=f"https://sam.gov/opp/{rec.get('_id')}/view",
        source="sam.gov",
        extra={"set_aside_code": sol.get("setAside"), "via": "sgs-public-search"},
    )


def public_opportunities_by_naics(
    wanted_naics: set[str], posted_within_days: int = 1, open_only: bool = True,
) -> dict[str, list[Opportunity]]:
    """Same contract as `bulk_opportunities_by_naics`, served by the public search API.

    Search returns every ACTIVE notice for a NAICS, so the recency window is applied
    HERE rather than server-side (the API ignored a publishDate range in testing).
    Details are fetched only for the survivors, concurrently.
    """
    if not wanted_naics:
        return {}
    today_iso = _utc_today().isoformat()
    cutoff = (_utc_today() - timedelta(days=posted_within_days)).isoformat() if posted_within_days > 0 else None

    # 1) search per NAICS, keep only recent + still-open, dedupe across codes
    picked: dict[str, tuple[dict, str]] = {}
    searched = expired = decided = 0
    for code in sorted(wanted_naics):
        try:
            results = _sgs_search_naics(code)
        except Exception as exc:  # noqa: BLE001 — one NAICS failing must not sink the run
            logger.warning("SAM.gov public search failed for NAICS %s: %s", code, exc)
            continue
        searched += len(results)
        for rec in results:
            nid = rec.get("_id")
            if not nid or nid in picked or rec.get("isCanceled"):
                continue
            if not _is_biddable((rec.get("type") or {}).get("value"), rec.get("title")):
                decided += 1  # already won / sole-sourced — nothing to bid on
                continue
            posted = (rec.get("publishDate") or "")[:10]
            if cutoff and (not posted or posted < cutoff):
                continue
            if open_only:
                deadline = (rec.get("responseDate") or "")[:10]
                if deadline and deadline < today_iso:
                    expired += 1
                    continue
            picked[nid] = (rec, code)

    # 2) fetch details concurrently (only for what we are keeping)
    buckets: dict[str, list[Opportunity]] = defaultdict(list)
    if picked:
        with ThreadPoolExecutor(max_workers=min(_SGS_DETAIL_WORKERS, len(picked))) as pool:
            details = dict(zip(picked, pool.map(_sgs_detail, list(picked))))
        for nid, (rec, code) in picked.items():
            buckets[code].append(_sgs_to_opportunity(rec, details.get(nid) or {}, code))

    logger.info(
        "SAM.gov public search: %d notices seen, %d kept (%d past-deadline, %d already-decided) "
        "across %d NAICS (last %dd)",
        searched, sum(len(v) for v in buckets.values()), expired, decided,
        len(buckets), posted_within_days,
    )
    return buckets


# ---------------------------------------------------------------------------
# One notice from a link a person pastes (the "Add proposal → SAM.gov link" path). Public
# endpoints only: the API key's daily quota is too small to spend on single imports.
# ---------------------------------------------------------------------------
_NOTICE_ID = re.compile(r"\b([0-9a-f]{32})\b", re.I)
_ORG_URL = "https://sam.gov/api/prod/federalorganizations/v1/organizations/{oid}"
_NOTICE_TYPES = {
    "o": "Solicitation", "k": "Combined Synopsis/Solicitation", "p": "Presolicitation",
    "r": "Sources Sought", "s": "Special Notice", "a": "Award Notice", "u": "Justification",
    "g": "Sale of Surplus Property", "i": "Intent to Bundle Requirements",
}


def notice_id_from_url(text: str) -> str | None:
    """The 32-character notice id in any SAM.gov opportunity link (sam.gov/opp/<id>/view,
    sam.gov/workspace/contract/opp/<id>/view, ...) or the bare id itself."""
    m = _NOTICE_ID.search(text or "")
    return m.group(1).lower() if m else None


def _agency_path(org_id: str | None) -> str | None:
    if not org_id:
        return None
    try:
        r = httpx.get(_ORG_URL.format(oid=org_id), headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT)
        r.raise_for_status()
        org = (((r.json() or {}).get("_embedded") or [{}])[0] or {}).get("org") or {}
        path = org.get("fullParentPathName") or org.get("name")
        return path.replace(".", " › ") if path else None
    except Exception as exc:  # noqa: BLE001 — the agency name is nice to have, not required
        logger.debug("SAM.gov organization lookup failed for %s: %s", org_id, exc)
        return None


class NotBiddable(Exception):
    """The notice exists but there is nothing to bid on (an award, a cancellation…). The message
    is written for the person who pasted the link."""


def _money(v) -> str:  # noqa: ANN001
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return ""


def _biddability(raw: dict) -> tuple[str | None, str | None]:
    """(why it can't be bid on, a warning worth showing) for one public notice record."""
    d = raw.get("data2") or {}
    kind = d.get("type")
    award = d.get("award") or {}
    if kind == "a":
        who = ((award.get("awardee") or {}).get("name") or "").strip()
        bits = ", ".join(b for b in (_money(award.get("amount")), _clean_date(award.get("date"))) if b)
        return (f"This notice announces an award{' to ' + who if who else ''}"
                f"{' (' + bits + ')' if bits else ''}, not an open bid. Nothing to bid on here."), None
    if kind == "u":
        return ("This notice is a justification: it explains why a contract went to a company without "
                "full competition. It isn't an open bid."), None
    if kind == "g":
        return "This notice is a sale of government property, not a contract to bid on.", None
    if raw.get("cancelled"):
        return "This notice was cancelled by the agency, so there is nothing to bid on.", None
    if raw.get("deleted"):
        return "This notice was removed from SAM.gov.", None
    if raw.get("archived"):
        return "This notice is archived (closed) on SAM.gov, so it can't be bid on any more.", None
    due = _clean_date(((d.get("solicitation") or {}).get("deadlines") or {}).get("response"))
    if due and due < _utc_today().isoformat():
        return None, f"Its response deadline ({due}) has already passed: added for reference."
    if kind == "s":
        return None, "This is a special notice (for example an industry day), not a solicitation yet."
    return None, None


def public_opportunity(notice_id: str) -> Opportunity | None:
    """One notice as our Opportunity, from SAM.gov's public notice page. None if not found.
    Raises NotBiddable for an award, justification, sale, or a cancelled/archived notice."""
    try:
        r = httpx.get(_SGS_DETAIL_URL.format(nid=notice_id), headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        raw = r.json() or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("SAM.gov notice %s could not be fetched: %s", notice_id, exc)
        raise
    d = raw.get("data2") or {}
    if not d.get("title"):
        return None
    blocked, warning = _biddability(raw)
    if blocked:
        raise NotBiddable(blocked)
    sol = d.get("solicitation") or {}
    naics = ((d.get("naics") or [{}])[0].get("code") or [None])[0]
    pocs = d.get("pointOfContact") or []
    poc = next((p for p in pocs if p.get("email")), pocs[0] if pocs else {})
    pop = d.get("placeOfPerformance") or {}
    pop_str = ", ".join(p for p in [(pop.get("city") or {}).get("name"), (pop.get("state") or {}).get("code"),
                                    None if (pop.get("city") or pop.get("state")) else (pop.get("country") or {}).get("name")]
                        if p) or None
    set_aside = sol.get("setAside")
    return Opportunity(
        title=d["title"].strip(),
        solicitation_number=(d.get("solicitationNumber") or "").strip() or None,
        notice_id=notice_id,
        agency=_agency_path(d.get("organizationId")),
        naics=naics,
        psc_code=d.get("classificationCode"),
        place_of_performance=pop_str,
        set_aside=None if not set_aside or set_aside == "NONE" else set_aside,
        opp_type=_NOTICE_TYPES.get(d.get("type") or "", d.get("type")),
        posted_date=_clean_date(raw.get("postedDate")),
        response_deadline=_clean_date((sol.get("deadlines") or {}).get("response")),
        poc_name=poc.get("fullName"),
        poc_email=poc.get("email"),
        link=f"https://sam.gov/opp/{notice_id}/view",
        source="sam.gov",
        extra={"via": "pasted-link", "set_aside_code": set_aside, "import_warning": warning,
               "response_deadline_full": (sol.get("deadlines") or {}).get("response")},
    )


# ---------------------------------------------------------------------------------------
# Looking for one contract's re-bid: every notice from one contracting office
# ---------------------------------------------------------------------------------------
# The same public search, asked a different way. The daily pull only brings in open notices in
# a company's own NAICS codes. A re-bid can be posted under another code, and by the time
# someone looks it may already be closed or awarded, so this asks the office directly: all of
# its notices since a date, open or not, including award notices (which name the winner).

def sam_office_ids(office_name: str) -> list[str]:
    """SAM.gov's ids for a contracting office, by its name.

    One name is often several records (ACC-APG has one per buying code), and nothing maps a
    name to them directly, so this searches for the name and keeps the offices on the results
    that are called exactly that.
    """
    name = " ".join((office_name or "").split())
    if not name:
        return []
    params = {"index": "opp", "mode": "search", "mfe": "opp", "sort": "-modifiedDate",
              "page": "0", "size": "200", "q": name, "qMode": "EXACT"}
    resp = httpx.get(_SGS_SEARCH_URL, params=params, headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT)
    resp.raise_for_status()
    ids: dict[str, int] = {}
    for rec in ((resp.json() or {}).get("_embedded") or {}).get("results") or []:
        last = (rec.get("organizationHierarchy") or [{}])[-1]
        if (last.get("name") or "").strip().lower() == name.lower() and last.get("organizationId"):
            ids[str(last["organizationId"])] = ids.get(str(last["organizationId"]), 0) + 1
    return [i for i, _ in sorted(ids.items(), key=lambda kv: -kv[1])][:8]


def sam_office_notices(office_id: str, since: date, naics: str | None = None,
                       psc: str | None = None) -> list[dict]:
    """One office's notices published since `since`, open or closed, for one NAICS or service
    code. Each: id, title, type, active, posted, due, solicitation number, office, winner."""
    params = {"index": "opp", "mode": "search", "mfe": "opp", "sort": "-modifiedDate",
              "page": "0", "size": "200", "organization_id": office_id,
              "publish_date.from": f"{since.isoformat()}-00:00",
              "publish_date.to": f"{(_utc_today() + timedelta(days=1)).isoformat()}-00:00"}
    if naics:
        params["naics"] = naics
    if psc:
        params["psc"] = psc
    resp = httpx.get(_SGS_SEARCH_URL, params=params, headers=_SGS_HEADERS, timeout=_SGS_TIMEOUT)
    resp.raise_for_status()
    out = []
    for rec in ((resp.json() or {}).get("_embedded") or {}).get("results") or []:
        if rec.get("isCanceled"):
            continue
        nid = rec.get("_id")
        out.append({
            "id": nid, "title": (rec.get("title") or "").strip(),
            "type": (rec.get("type") or {}).get("value"),
            "active": bool(rec.get("isActive")),
            "posted_date": str(rec.get("publishDate") or "")[:10] or None,
            "response_deadline": str(rec.get("responseDate") or "")[:10] or None,
            "solicitation_number": rec.get("solicitationNumber"),
            "office": (rec.get("organizationHierarchy") or [{}])[-1].get("name"),
            "awardee": ((rec.get("award") or {}).get("awardee") or {}).get("name"),
            "link": f"https://sam.gov/opp/{nid}/view" if nid else None,
        })
    return out
