"""USAspending.gov — public award records, no key and no quota.

Two reads, both from the award search:

    past_awards(uei)   the company's own contracts (its "fit profile")
    expiring(...)      other firms' contracts in the company's NAICS codes, at one agency,
                       whose CURRENT end date falls inside a window

and `award_detail`, which adds what the search does not return: the contracting office, the
set-aside, how many offers came in, and the end date if every option is exercised.

The search has no end-date filter (its time filter is the action date), so `expiring` sorts by
end date, newest first, and walks pages: it skips the far-future rows at the top and stops at
the first row that has already ended. Its `hasNext` flag is wrong past the first few thousand
rows, so paging goes by the rows themselves.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Iterator
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

BASE = "https://api.usaspending.gov"
CONTRACTS = ["A", "B", "C", "D"]  # BPA call, purchase order, delivery/task order, definitive contract
_FIELDS = [
    "Award ID", "Recipient Name", "Recipient UEI", "Start Date", "End Date", "Award Amount",
    "Awarding Agency", "Awarding Sub Agency", "Contract Award Type", "Description", "NAICS", "PSC",
    "generated_internal_id",
]
_PAGE = 100
_TOGETHER = 3   # pages of one agency read at the same time
_HEADERS = {"Content-Type": "application/json", "User-Agent": "govcon-client"}


def fiscal_years_back(n: int = 5, today: date | None = None) -> str:
    """The first day of the fiscal year `n` fiscal years back, counting the current one."""
    d = today or date.today()
    fy = d.year + 1 if d.month >= 10 else d.year
    return f"{fy - n}-10-01"


def _call(method: str, path: str, body: dict | None = None, tries: int = 3) -> dict:
    last: Exception | None = None
    for attempt in range(tries):
        try:
            r = httpx.request(method, BASE + path, json=body, headers=_HEADERS, timeout=90)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(f"USAspending {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            last = exc
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500 \
                    and exc.response.status_code != 429:
                raise  # a 400 will be a 400 next time too
            time.sleep(2 * (attempt + 1))
    raise last  # type: ignore[misc]


def _code(v) -> str | None:  # noqa: ANN001
    return (v or {}).get("code") if isinstance(v, dict) else (v or None)


def _row(r: dict) -> dict:
    key = r.get("generated_internal_id")
    return {
        "key": key,
        "award_id": r.get("Award ID"),
        "recipient": r.get("Recipient Name"),
        "recipient_uei": r.get("Recipient UEI"),
        "start_date": r.get("Start Date"),
        "end_date": r.get("End Date"),
        "obligated": r.get("Award Amount"),
        "agency": r.get("Awarding Agency"),
        "sub_agency": r.get("Awarding Sub Agency"),
        "award_type": r.get("Contract Award Type"),
        "description": (r.get("Description") or "").strip() or None,
        "naics": _code(r.get("NAICS")),
        "psc": _code(r.get("PSC")),
        "url": f"https://www.usaspending.gov/award/{quote(key, safe='')}" if key else None,
    }


def _search(filters: dict, page: int, sort: str, order: str) -> list[dict]:
    body = {"filters": filters, "fields": _FIELDS, "page": page, "limit": _PAGE,
            "sort": sort, "order": order}
    return _call("POST", "/api/v2/search/spending_by_award/", body).get("results") or []


def past_awards(uei: str, today: date | None = None, max_pages: int = 5) -> list[dict]:
    """The company's own prime contracts over the last five fiscal years, largest first."""
    d = today or date.today()
    filters = {
        "award_type_codes": CONTRACTS,
        "recipient_search_text": [uei],
        "time_period": [{"start_date": fiscal_years_back(5, d), "end_date": d.isoformat()}],
    }
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        rows = _search(filters, page, "Award Amount", "desc")
        # The text search also matches a UEI quoted in someone else's record; keep ours only.
        out += [_row(r) for r in rows if (r.get("Recipient UEI") or "").upper() == uei.upper()]
        if len(rows) < _PAGE:
            break
    return out


def expiring(
    naics: list[str], sub_agency: str, window_start: date, window_end: date,
    min_value: float, max_value: float, max_pages: int = 240,
) -> Iterator[dict]:
    """Contracts in these NAICS codes at one agency whose current end date is in the window."""
    filters = {
        "award_type_codes": CONTRACTS,
        "naics_codes": sorted(set(naics)),
        "agencies": [{"type": "awarding", "tier": "subtier", "name": sub_agency}],
        "time_period": [{"start_date": fiscal_years_back(5, window_start),
                         "end_date": window_start.isoformat()}],
        "award_amounts": [{"lower_bound": int(min_value), "upper_bound": int(max_value)}],  # whole dollars only
    }
    lo, hi = window_start.isoformat(), window_end.isoformat()
    # Pages are read a few at a time (a large agency has over a hundred of them) but handled in
    # order, because the stop condition depends on the order.
    with ThreadPoolExecutor(max_workers=_TOGETHER) as pool:
        for first in range(1, max_pages + 1, _TOGETHER):
            pages = range(first, min(first + _TOGETHER, max_pages + 1))
            for rows in pool.map(lambda p: _search(filters, p, "End Date", "desc"), pages):
                if not rows:
                    return
                for r in rows:
                    end = r.get("End Date") or ""
                    if end > hi:
                        continue          # still running past the window
                    if end < lo:
                        return            # sorted newest-first: everything after this has ended
                    yield _row(r)
    logger.warning("USAspending: %s hit the %d-page limit before reaching today", sub_agency, max_pages)


def award_detail(key: str) -> dict:
    """What the search leaves out for one award. Missing values stay None, never guessed."""
    d = _call("GET", f"/api/v2/awards/{quote(key, safe='')}/")
    c = d.get("latest_transaction_contract_data") or {}
    pop = d.get("period_of_performance") or {}
    parent = d.get("parent_award") or {}
    offers = c.get("number_of_offers_received")
    return {
        "office": ((d.get("awarding_agency") or {}).get("office_agency_name") or "").strip() or None,
        "set_aside": c.get("type_set_aside_description") or None,
        "offers": int(offers) if str(offers or "").isdigit() else None,
        "competition": c.get("extent_competed_description") or None,
        "pricing_type": c.get("type_of_contract_pricing_description") or None,
        "potential_end_date": (pop.get("potential_end_date") or "")[:10] or None,
        "ceiling": d.get("base_and_all_options"),
        "vehicle": parent.get("piid") or None,
        "vehicle_key": parent.get("generated_unique_award_id") or None,
        # Orders under a multiple-award vehicle are offered to its holders only.
        "vehicle_multiple": (parent.get("multiple_or_single_aw_desc") or "").upper().startswith("MULTIPLE")
                            if parent else None,
    }


def award_end_date(key: str) -> str | None:
    """The award's current end date as the record stands today (it moves when a contract is
    extended)."""
    d = _call("GET", f"/api/v2/awards/{quote(key, safe='')}/")
    return ((d.get("period_of_performance") or {}).get("end_date") or "")[:10] or None


def vehicle_detail(vehicle_key: str) -> dict:
    """The contract vehicle (the parent contract) an order was placed under.

    `solicitation` is what identifies the vehicle itself: on a multiple-award vehicle every
    holder has its own contract number, but all of them came from the one solicitation. Two
    companies hold the same vehicle when their parent contracts share it.
    """
    d = _call("GET", f"/api/v2/awards/{quote(vehicle_key, safe='')}/")
    c = d.get("latest_transaction_contract_data") or {}
    return {
        "piid": d.get("piid"),
        "solicitation": (c.get("solicitation_identifier") or "").strip().upper() or None,
        "name": " ".join((d.get("description") or "").split())[:140] or None,
        "end_date": ((d.get("period_of_performance") or {}).get("end_date") or "")[:10] or None,
        "holder": (d.get("recipient") or {}).get("recipient_name"),
    }


def new_awards(sub_agency: str, naics: str | None, psc: str | None, since: date,
               recipient_uei: str | None = None, limit: int = 100) -> list[dict]:
    """Contracts at one agency that STARTED on or after `since`, for one NAICS and service
    code, newest first. With `recipient_uei`, only that company's. Used to see whether the
    work of a contract that is ending has already been awarded again."""
    filters: dict = {
        "award_type_codes": CONTRACTS,
        "agencies": [{"type": "awarding", "tier": "subtier", "name": sub_agency}],
        "time_period": [{"start_date": since.isoformat(), "end_date": date.today().isoformat(),
                         "date_type": "new_awards_only"}],
    }
    if naics:
        filters["naics_codes"] = [naics]
    if psc:
        filters["psc_codes"] = [psc]
    if recipient_uei:
        filters["recipient_search_text"] = [recipient_uei]
    body = {"filters": filters, "fields": _FIELDS, "page": 1, "limit": limit,
            "sort": "Start Date", "order": "desc"}
    rows = _call("POST", "/api/v2/search/spending_by_award/", body).get("results") or []
    if recipient_uei:
        rows = [r for r in rows if (r.get("Recipient UEI") or "").upper() == recipient_uei.upper()]
    return [_row(r) for r in rows]
