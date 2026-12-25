"""Pursuits: reading everything a pursuit's page shows, and putting its next step on Today.

`agent/pursuit.py` holds the rules as plain functions. This module fetches what they need
(the company's past awards, that office's notices, who the company already knows) and writes
the Today cards. It is deliberately narrow: `plan_cards` touches only the two pursuit card
kinds, so pressing Pursue never re-plans the rest of an organization's day.
"""
from __future__ import annotations

import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from agent import pursuit as rules
from agent.company_profile import _org
from client.upcoming_store import get_upcoming_store

logger = logging.getLogger(__name__)

CARD_KINDS = ["pursuit_step", "pursuit_notice"]
HORIZON_DAYS = 30
_NOTICE_FIELDS = {"title": 1, "opp_type": 1, "agency": 1, "naics": 1, "psc_code": 1, "posted_date": 1,
                  "response_deadline": 1, "poc_name": 1, "poc_email": 1, "link": 1, "stage": 1}
_BID_TYPES = ["Sources Sought", "Special Notice", "Presolicitation", "Solicitation",
              "Combined Synopsis/Solicitation"]


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


# ---- what the rules need ------------------------------------------------------------------
def company(organization_id: str, profile: dict) -> dict:
    """The company's side of the "can we bid" facts: its SAM.gov business types and the largest
    contract it has held. Read from what is already stored; no outside call."""
    org = _org(organization_id) or {}
    details = org.get("company_details") or {}
    types = details.get("business_types")
    if types is None and org.get("uei"):
        try:
            from utils.sam_gov import entity_cached

            types = (entity_cached(org["uei"]) or {}).get("business_types")
        except Exception:  # noqa: BLE001 — the fact then says "nothing on file"
            logger.warning("Pursuit: no SAM.gov business types for org %s", organization_id, exc_info=True)
    past = profile.get("past_awards") or []
    return {"name": details.get("legal_business_name") or org.get("name"),
            "business_types": types or [],
            "largest_contract": max((a.get("obligated") or 0 for a in past), default=0)}


def office_notices(organization_id: str, offices: list[str | None]) -> list[dict]:
    """The Pipeline's notices from these contracting offices, of a kind that could be a re-bid or
    names a contact. Filtered by office in the database: an org holds thousands of notices and a
    pursuit cares about a dozen. SAM.gov writes the office as the last part of the agency path,
    sometimes followed by an office code in brackets."""
    import re

    from client.crm_store import get_crm_store

    names = sorted({o.strip() for o in offices if o and o.strip()})
    if not names:
        return []
    ends_with = "›\\s*(?:" + "|".join(re.escape(n) for n in names) + ")\\s*(?:\\(\\d+\\))?\\s*$"
    return list(get_crm_store().opps.find(
        {"organization_id": organization_id, "opp_type": {"$in": _BID_TYPES},
         "agency": {"$regex": ends_with, "$options": "i"}}, _NOTICE_FIELDS))


def _owner_names(organization_id: str, emails: set[str]) -> dict[str, str]:
    from auth.database import get_mongodb_client

    if not emails:
        return {}
    cur = get_mongodb_client().get_database()["users"].find(
        {"email": {"$in": sorted(emails)}}, {"email": 1, "firstName": 1, "lastName": 1})
    return {u["email"].lower(): " ".join(x for x in [u.get("firstName"), u.get("lastName")] if x) or u["email"]
            for u in cur}


def known(organization_id: str, emails: list[str], incumbent: str | None) -> dict:
    """Who in the company already knows these people, from the contact graph.

    Across every employee's contacts, because the point is that one person cannot know who a
    colleague knows. Returns only the fact of the relationship (whose contact, how many
    messages, when last): never anything from a message.
    """
    from client import graph_store

    out: dict = {"ok": True, "by_email": {}, "incumbent": []}
    key = rules.company_key(incumbent)
    try:
        g = graph_store.get_graph(organization_id)
        if emails:
            res = g.ro_query(
                "MATCH (p:Person) WHERE p.email IN $emails "
                "RETURN p.email, p.owner_email, coalesce(p.corr_count, 0), p.last_contact",
                params={"emails": emails})
            for email, owner, corr, last in res.result_set:
                out["by_email"].setdefault(email, []).append(
                    {"owner_email": owner, "messages": corr or 0, "last_contact": last})
        if len(key) >= 4:
            res = g.ro_query(
                "MATCH (p:Person) OPTIONAL MATCH (p)-[:WORKS_AT]->(c:Company) WITH p, c "
                "WHERE toLower(coalesce(c.name, '')) CONTAINS $k OR toLower(coalesce(p.company, '')) CONTAINS $k "
                "RETURN p.name, p.email, p.title, coalesce(c.name, p.company), p.owner_email, "
                "coalesce(p.corr_count, 0), p.last_contact ORDER BY coalesce(p.corr_count, 0) DESC LIMIT 12",
                params={"k": key})
            seen: dict[str, dict] = {}
            for name, email, title, comp, owner, corr, last in res.result_set:
                person = seen.setdefault(email, {"name": name, "email": email, "title": title,
                                                 "company": comp, "known_by": []})
                person["known_by"].append({"owner_email": owner, "messages": corr or 0, "last_contact": last})
            out["incumbent"] = list(seen.values())
    except Exception:  # noqa: BLE001 — the page says the contacts could not be checked
        logger.warning("Pursuit: contact graph lookup failed for org %s", organization_id, exc_info=True)
        out["ok"] = False
    owners = {k["owner_email"].lower() for rows in out["by_email"].values() for k in rows if k.get("owner_email")}
    owners |= {k["owner_email"].lower() for p in out["incumbent"] for k in p["known_by"] if k.get("owner_email")}
    names = _owner_names(organization_id, owners)
    for rows in list(out["by_email"].values()) + [p["known_by"] for p in out["incumbent"]]:
        for k in rows:
            k["owner"] = names.get((k.get("owner_email") or "").lower()) or k.get("owner_email")
    return out


def _linked(organization_id: str, opportunity_id: str | None) -> dict | None:
    if not opportunity_id:
        return None
    from client.crm_store import get_crm_store

    found = get_crm_store().opportunities_by_id(
        organization_id, [opportunity_id], ("title", "stage", "response_deadline", "opp_type"))
    opp = found.get(opportunity_id)
    return {"id": opportunity_id, **{k: opp.get(k) for k in ("title", "stage", "response_deadline", "opp_type")}} \
        if opp else None


# ---- has the re-bid already happened? ------------------------------------------------------
def _notices_from_sam(c: dict, profile: dict, since: date) -> list[dict]:
    """Every notice the contract's office has published since `since`, for its NAICS or its
    service code. An office name maps to several SAM.gov records; the ids are remembered."""
    from utils import sam_gov

    office = (c.get("office") or "").strip()
    if not office:
        return []
    known = dict(profile.get("sam_offices") or {})
    ids = known.get(office)
    if ids is None:
        ids = sam_gov.sam_office_ids(office)
        if ids:
            known[office] = ids
            get_upcoming_store().save_profile(profile["organization_id"], {"sam_offices": known})
    asks = [(i, c.get("naics"), None) for i in ids if c.get("naics")]
    asks += [(i, None, c.get("psc")) for i in ids if c.get("psc")]
    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for rows in pool.map(lambda a: sam_gov.sam_office_notices(a[0], since, a[1], a[2]), asks):
            out += rows
    return out


def _awards_since(c: dict, since: date) -> list[dict]:
    """Contracts the same agency has started since `since` for the same work, each with its
    office looked up: the current holder's, and the largest of everyone else's."""
    from utils import usaspending

    agency = c.get("sub_agency")
    if not agency or not c.get("naics"):
        return []
    rows = usaspending.new_awards(agency, c.get("naics"), c.get("psc"), since)
    holder = (c.get("recipient_uei") or "").upper()
    theirs = usaspending.new_awards(agency, c.get("naics"), None, since, recipient_uei=holder) if holder else []
    seen: dict[str, dict] = {}
    for r in theirs[:8] + sorted(rows, key=lambda r: -(r.get("obligated") or 0))[:14]:
        if r.get("key") and r["key"] != c.get("key"):
            seen.setdefault(r["key"], r)

    def office(r: dict) -> dict:
        try:
            r["office"] = usaspending.award_detail(r["key"]).get("office")
        except Exception:  # noqa: BLE001 — without its office it cannot be matched, so it is dropped
            logger.warning("Pursuit check: no detail for %s", r.get("award_id"), exc_info=True)
        return r

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(office, seen.values()))


def run_check(organization_id: str, key: str) -> dict | None:
    """Look for the re-bid: SAM.gov for the office's notices, USAspending for an extension and
    for new contracts. Each source is tried on its own, and one that fails is named on the
    page rather than read as "nothing found"."""
    from client.crm_store import get_crm_store
    from utils import usaspending

    store = get_upcoming_store()
    p = store.pursuit(organization_id, key)
    if not p:
        return None
    c = p.get("contract") or {}
    today = today_utc()
    since = today - timedelta(days=rules.CHECK_DAYS)
    profile = {**store.profile(organization_id), "organization_id": organization_id}
    errors: list[str] = []
    change: dict = {}

    extended = (p.get("check") or {}).get("extended")
    try:
        now = usaspending.award_detail(key)
        latest = usaspending.award_end_date(key)
        if latest and c.get("end_date") and latest > c["end_date"]:
            extended = {"from": c["end_date"], "to": latest}
            change["contract.end_date"] = latest
        for f in ("potential_end_date", "ceiling", "offers"):
            if now.get(f) is not None:
                change[f"contract.{f}"] = now[f]
    except Exception:  # noqa: BLE001
        logger.warning("Pursuit check: USAspending award lookup failed for %s", key, exc_info=True)
        errors.append("USAspending could not be reached to see whether the contract was extended.")

    notices: list[dict] = []
    try:
        found = _notices_from_sam(c, profile, since)
        ids = [n["id"] for n in found if n.get("id")]
        mine = {d.get("notice_id"): str(d["_id"]) for d in get_crm_store().opps.find(
            {"organization_id": organization_id, "notice_id": {"$in": ids}}, {"notice_id": 1})} if ids else {}
        notices = rules.sort_notices(c, found, mine)[:25]
    except Exception:  # noqa: BLE001
        logger.warning("Pursuit check: SAM.gov search failed for %s", key, exc_info=True)
        errors.append("SAM.gov could not be searched for this office's notices.")

    awards: dict = {"incumbent": [], "others": []}
    try:
        awards = rules.sort_awards(c, _awards_since(c, since))
    except Exception:  # noqa: BLE001
        logger.warning("Pursuit check: USAspending new-award search failed for %s", key, exc_info=True)
        errors.append("USAspending could not be searched for new contracts.")

    change["check"] = {"status": "done", "at": datetime.now(timezone.utc), "since": since.isoformat(),
                       "notices": notices, "awards": awards, "extended": extended, "errors": errors}
    return store.update_pursuit(organization_id, key, {"$set": change})


def check_out(p: dict, today: date) -> dict:
    """The check as the page shows it: what was found, minus what the person ruled out."""
    check = p.get("check") or {}
    f = rules.open_findings(p)
    return {"status": check.get("status") or "never", "at": check.get("at"), "since": check.get("since"),
            "summary": rules.check_sentence(p, today) if check.get("status") == "done" else None,
            "notices": f["notices"], "incumbent": f["incumbent"], "others": f["others"],
            "extended": f["extended"], "errors": check.get("errors") or []}


# ---- the page and the list ----------------------------------------------------------------
def _contract_out(contract: dict) -> dict:
    return {**contract, "title": rules.pretty(contract.get("description")) or contract.get("award_id"),
            "recipient_name": rules.company_name(contract.get("recipient"))}


def summary(p: dict, today: date) -> dict:
    """One row of the Pursuing list."""
    c = p.get("contract") or {}
    step = rules.next_step(p, today) if p.get("status") == "pursuing" else None
    found = rules.finding_ids(p)
    return {
        "key": p["key"], "status": p.get("status"), "role": p.get("role"),
        "title": rules.pretty(c.get("description")) or c.get("award_id"),
        "award_id": c.get("award_id"), "office": c.get("office"), "sub_agency": c.get("sub_agency"),
        "recipient": rules.company_name(c.get("recipient")), "obligated": c.get("obligated"),
        "end_date": c.get("end_date"), "days_left": rules.days_left(c, today),
        "next": {k: step[k] for k in ("id", "title", "due_on", "behind")} if step else None,
        "notices": 0 if p.get("linked_opportunity_id") else len(found),
        "linked_opportunity_id": p.get("linked_opportunity_id"),
    }


def page(organization_id: str, p: dict, today: date | None = None) -> dict:
    """Everything the pursuit page shows, in one read."""
    today = today or today_utc()
    store = get_upcoming_store()
    profile = store.profile(organization_id)
    c = p.get("contract") or {}
    notices = office_notices(organization_id, [c.get("office")])
    people = rules.office_people(c.get("office"), notices)
    who = known(organization_id, [x["email"] for x in people], c.get("recipient"))
    for x in people:
        x["known_by"] = who["by_email"].get(x["email"], [])
    people.sort(key=lambda x: (not x["known_by"], -(x["notices"])))
    return {
        "key": p["key"], "status": p.get("status"), "role": p.get("role"),
        "contract": _contract_out(c), "days_left": rules.days_left(c, today),
        "steps": rules.plan(p, today),
        "facts": rules.bid_facts(c, company(organization_id, profile)),
        "people": {"office": people[:12], "incumbent": who["incumbent"], "checked": who["ok"]},
        "past": rules.closest_past(c, profile.get("past_awards") or []),
        "check": check_out(p, today),
        "linked": _linked(organization_id, p.get("linked_opportunity_id")),
        "notes": sorted(p.get("notes") or [], key=lambda n: str(n.get("at")), reverse=True),
        "owner_email": p.get("owner_email"), "created_at": p.get("created_at"),
    }


def patch(organization_id: str, p: dict, notices: bool = False) -> dict:
    """What a change to a pursuit can alter, to merge into the page the browser already has.

    A click (a step ticked, a note added) changes the steps and the notes, not the contract's
    facts or who the company knows, so those are not read again. `notices` is for the changes
    that move the findings (ruling one out, linking a bid).
    """
    today = today_utc()
    out = {
        "key": p["key"], "status": p.get("status"), "role": p.get("role"),
        "steps": rules.plan(p, today),
        "notes": sorted(p.get("notes") or [], key=lambda n: str(n.get("at")), reverse=True),
    }
    if notices:
        out["check"] = check_out(p, today)
        out["linked"] = _linked(organization_id, p.get("linked_opportunity_id"))
    return out


# ---- Today --------------------------------------------------------------------------------
def plan_cards(organization_id: str, today: date | None = None) -> int:
    """Put each live pursuit's next step on Today, and a card when its office posts a notice
    that could be the re-bid. Writes and closes ONLY the two pursuit card kinds."""
    from client.crm_store import get_crm_store
    from models.action import dedupe_key

    today = today or today_utc()
    horizon = today + timedelta(days=HORIZON_DAYS)
    pursuits = get_upcoming_store().list_pursuits(organization_id, "pursuing")
    plans: list[dict] = []
    live: list[str] = []
    for p in pursuits:
        c = p.get("contract") or {}
        name = rules.short(rules.pretty(c.get("description")) or c.get("award_id") or "this contract")
        owner = [p["owner_id"]] if p.get("owner_id") else []
        end = c.get("end_date")
        base = {"organization_id": organization_id, "assigned_to": owner, "opportunity_id": None,
                "contact_email": None, "ref_id": p["key"], "hard_deadline": end, "infeasible": False}

        step = rules.next_step(p, today)
        if step:
            key = dedupe_key(organization_id, "pursuit_step", None, f"{p['key']}:{step['id']}")
            live.append(key)
            if date.fromisoformat(step["due_on"]) <= horizon:
                held = f"Held by {rules.company_name(c.get('recipient')) or 'another company'}"
                plans.append({**base, "dedupe_key": key, "kind": "pursuit_step",
                              "title": f"{step['title']} — “{name}”",
                              "reason": f"{held}, ends {rules.nice_day(end)}. {step['why']}",
                              "due_on": step["due_on"],
                              "urgency": "high" if step["behind"] else "normal"})

        found = [] if p.get("linked_opportunity_id") else rules.finding_ids(p)
        if found:
            # Keyed on what was found, so something new brings a new card and the same findings
            # a person has already seen do not.
            key = dedupe_key(organization_id, "pursuit_notice", None,
                             f"{p['key']}:{hashlib.sha1('|'.join(found).encode()).hexdigest()[:12]}")
            live.append(key)
            plans.append({**base, "dedupe_key": key, "kind": "pursuit_notice",
                          "title": f"Check what Collecct found — “{name}”",
                          "reason": rules.check_sentence(p, today),
                          "due_on": today.isoformat(), "urgency": "high"})
    crm = get_crm_store()
    crm.upsert_actions(plans)
    crm.close_stale_actions(organization_id, CARD_KINDS, live)
    return len(plans)
