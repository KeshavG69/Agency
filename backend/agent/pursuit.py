"""A pursuit: a contract that is about to end, which the company has decided to go after.

Pressing "Pursue" on the Upcoming list makes one. It answers the three questions a person has
at that moment, from records, without a model:

    Can we bid?       the vehicle, the set-aside, the size and how it was competed last time
    Who do we talk to?  the people named on that office's notices, and anyone we already know
    What do we do, and when?  five steps, each dated backwards from the day the contract ends

Everything here is a plain function over data already stored, so the same pursuit gives the
same answer every day. Facts are stated with where they came from. Where the record is silent
the fact says so: nothing is inferred about a company's eligibility.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

# How long before the contract ends each step should be finished. A recompete is usually
# decided by who the office already knows, so the work starts a year and a half out.
STEP_ORDER = ("qualify", "meet_office", "team", "past_performance", "find_rfp")
LEAD_DAYS = {"qualify": 10_000, "meet_office": 540, "team": 365, "past_performance": 270, "find_rfp": 240}
# Inside this many days the re-bid is probably already out, so finding it comes first.
LATE_DAYS = 120
ROLES = ("prime", "sub")

_SUFFIXES = {"inc", "llc", "corp", "corporation", "co", "company", "ltd", "lp", "llp", "the", "of",
             "and", "group", "holdings", "incorporated", "limited", "services", "solutions",
             "technologies", "technology", "systems", "international", "associates"}
EARLY = {"sources sought", "special notice", "presolicitation"}
BID_TYPES = EARLY | {"solicitation", "combined synopsis/solicitation"}
_NO_REPLY = ("noreply", "no-reply", "donotreply", "do-not-reply")


def _day(value) -> date | None:  # noqa: ANN001
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _money(v) -> str:  # noqa: ANN001
    v = float(v or 0)
    if v >= 1e9:
        return f"${v / 1e9:.1f}B".replace(".0B", "B")
    if v >= 1e6:
        return f"${v / 1e6:.1f}M".replace(".0M", "M")
    if v >= 1e4:
        return f"${round(v / 1e3)}K"
    return f"${v:,.0f}"


def _nice_day(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


def nice_day(value) -> str:  # noqa: ANN001
    d = _day(value)
    return _nice_day(d) if d else "on a date not on record"


def short(text: str, limit: int = 60) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


# Short words that are ordinary English, so a capitalised one is not an acronym. USAspending
# writes every description in capitals; anything short and NOT here is kept in capitals,
# because it is far more often an acronym (PMO, SETA, GAIT) than a word.
_SMALL = {"a", "an", "the", "of", "for", "and", "to", "in", "on", "at", "by", "with", "or", "as", "is",
          "are", "be", "from", "all", "per", "new", "task", "base", "work", "this", "that", "year",
          "test", "data", "site", "plan", "team", "unit", "air", "sea", "land", "bed", "area", "each",
          "its", "it", "not", "will", "has", "have", "into", "over", "under", "also", "any", "one",
          "two", "four", "five", "time", "full", "part", "use", "used", "user", "tool", "lab", "labs",
          "mid", "long", "high", "low", "fire", "army", "navy", "core", "cost", "plus", "fee", "firm",
          "fund", "type", "line", "item", "kit", "aid", "war", "joint", "order", "range", "field", "tech",
          "east", "west", "blue", "star", "bear", "next", "open", "edge", "peak", "bay", "sun"}


def pretty(text: str | None) -> str | None:
    """A description written all in capitals, as sentence case that keeps its acronyms.

    "PROGRAM MANAGEMENT OPERATIONS (PMO) SUPPORT" -> "Program management operations (PMO) support".
    Text that already has lower-case letters is left exactly as written.
    """
    t = " ".join((text or "").split())
    if not t or t != t.upper():
        return t or None
    out = []
    for i, word in enumerate(t.split(" ")):
        core = re.sub(r"[^A-Za-z]", "", word)
        acronym = core and (len(core) <= 4 and core.lower() not in _SMALL
                            or any(ch.isdigit() for ch in word) or word.startswith("("))
        out.append(word if acronym else word.lower())
    s = " ".join(out)
    return s[:1].upper() + s[1:]


def days_left(contract: dict, today: date) -> int | None:
    end = _day(contract.get("end_date"))
    return (end - today).days if end else None


# ---- the steps ----------------------------------------------------------------------------
def _office(contract: dict) -> str:
    return contract.get("office") or contract.get("sub_agency") or "the contracting office"


def _step_text(step: str, contract: dict, role: str | None, late: bool, left: int | None) -> tuple[str, str]:
    """(title, why) for one step, in the words a card and the page both show."""
    vehicle = contract.get("vehicle_info") or {}
    if step == "qualify":
        return ("Confirm you can bid on this",
                "Check the vehicle, the set-aside and the size, then choose: bid as prime, "
                "join a team, or drop it.")
    if step == "meet_office":
        return (f"Introduce yourself to {_office(contract)}",
                "The people who write the next requirement should know your name before they "
                "write it. Start with the contacts listed under People.")
    if step == "team":
        if role == "sub":
            return ("Find a prime to team with",
                    "You cannot bid this alone, so the bid depends on a company that can taking "
                    "you on. Agree it while the strongest primes are still free.")
        return ("Decide whether to bid alone or with partners",
                "Settle who you bid with, and sign the teaming agreement, while the best partners "
                "are still free.")
    if step == "past_performance":
        return ("Choose the past contracts you will cite",
                "Pick two or three that match this work, and check their records and references "
                "are in order.")
    # find_rfp
    checked = (contract.get("_check") or {}).get("summary")
    if checked:
        return ("Check whether the re-bid is already out" if late else
                "Ask when the next order request goes out" if vehicle.get("multiple") else
                "Watch for the re-bid notice", checked)
    if late and left is not None:
        when = "has ended" if left < 0 else "ends today" if left == 0 else f"ends in {left} days"
        return ("Check whether the re-bid is already out",
                f"This contract {when}, so the re-bid has probably been posted, or already "
                "awarded. Check before spending time on anything else.")
    if vehicle.get("multiple"):
        return ("Ask when the next order request goes out",
                "Orders under this vehicle go straight to its holders and are usually not on "
                "SAM.gov. Ask the contracting office when the request is planned, then link it here.")
    return ("Watch for the re-bid notice",
            "Collecct checks this office's new SAM.gov notices every day and lists any that match "
            "under Notices. Link the one that is the re-bid.")


def plan(pursuit: dict, today: date) -> list[dict]:
    """The pursuit's steps in order, each with its day. Exactly one open step is `next`.

    A step is due on (contract end - its lead), or today when that day has already gone, so a
    contract found late has its whole plan compressed onto today, one step at a time. Close to
    the end the order changes: finding the re-bid moves to the front.
    """
    contract = dict(pursuit.get("contract") or {})
    # What the last check of SAM.gov and USAspending found, for the wording of "find the re-bid".
    if (pursuit.get("check") or {}).get("status") == "done":
        contract["_check"] = {"summary": check_sentence(pursuit, today)}
    left = days_left(contract, today)
    end = _day(contract.get("end_date"))
    late = left is not None and left <= LATE_DAYS
    order = ("find_rfp",) + tuple(s for s in STEP_ORDER if s != "find_rfp") if late else STEP_ORDER
    done = pursuit.get("steps") or {}
    out, found_next = [], False
    for step in order:
        title, why = _step_text(step, contract, pursuit.get("role"), late, left)
        start = end - timedelta(days=LEAD_DAYS[step]) if end else None
        due = today if start is None or start <= today else start
        state = done.get(step) or {}
        is_done = bool(state.get("done_at"))
        is_next = not is_done and not found_next
        found_next = found_next or is_next
        out.append({
            "id": step, "title": title, "why": why, "due_on": due.isoformat(),
            # "Confirm you can bid" has no date of its own: it is simply first.
            "behind": step != "qualify" and bool(start and start < today) and not is_done,
            "done": is_done, "done_at": state.get("done_at"), "done_by": state.get("done_by"),
            "next": is_next,
        })
    return out


def next_step(pursuit: dict, today: date) -> dict | None:
    return next((s for s in plan(pursuit, today) if s["next"]), None)


# ---- can we bid ---------------------------------------------------------------------------
def held_vehicles(past: list[dict], vehicles: dict[str, dict]) -> dict[str, str]:
    """solicitation -> the company's own contract number on that vehicle."""
    out: dict[str, str] = {}
    for a in past:
        v = vehicles.get(a.get("vehicle_key") or "") or {}
        if v.get("solicitation") and v.get("piid"):
            out.setdefault(v["solicitation"], v["piid"])
    return out


def vehicle_info(row: dict, vehicles: dict[str, dict], held: dict[str, str]) -> dict | None:
    """What is known about the vehicle a contract was ordered under, or None if it stands alone."""
    if not row.get("vehicle"):
        return None
    v = vehicles.get(row.get("vehicle_key") or "") or {}
    sol = v.get("solicitation")
    return {
        "piid": row.get("vehicle"), "solicitation": sol, "name": v.get("name"),
        "end_date": v.get("end_date"), "multiple": row.get("vehicle_multiple"),
        # None = the record does not say which solicitation the vehicle came from.
        "held": (sol in held) if sol else None, "held_via": held.get(sol) if sol else None,
    }


def _vehicle_label(v: dict) -> str:
    """The vehicle by its contract number, with its name only when the record has a real one
    (SEAPORT-NXG). Most records hold a paragraph of scope there, which is not a name."""
    name = (v.get("name") or "").strip()
    return f"{name} ({v['piid']})" if name and len(name) <= 40 else f"vehicle {v['piid']}"


def bid_facts(contract: dict, company: dict) -> list[dict]:
    """The facts that decide whether the company can bid, each with a tone and its evidence.

    tone: ok (nothing in the way), check (a person has to confirm), warn (a real obstacle).
    These are statements of record, never a verdict: the person makes the call.
    """
    facts: list[dict] = []
    v = contract.get("vehicle_info")
    end = _day(contract.get("end_date"))

    if not contract.get("vehicle"):
        facts.append({"label": "Vehicle", "tone": "ok",
                      "text": "A stand-alone contract, not an order under a vehicle. "
                              "The re-bid should be posted on SAM.gov for anyone to answer."})
    elif v and v.get("held"):
        facts.append({"label": "Vehicle", "tone": "ok",
                      "text": f"An order under {_vehicle_label(v)}. You hold a contract on the "
                              f"same vehicle ({v['held_via']}), so you can bid for its orders.",
                      "evidence": f"Both contracts came from solicitation {v['solicitation']}."})
    elif v and v.get("held") is False:
        facts.append({"label": "Vehicle", "tone": "warn",
                      "text": f"An order under {_vehicle_label(v)}. No contract of yours on this "
                              "vehicle is on record. Only its holders can bid for its orders, so "
                              "the way in is as a subcontractor to one of them.",
                      "evidence": f"The vehicle came from solicitation {v['solicitation']}; none of "
                                  "your past awards did."})
    else:
        facts.append({"label": "Vehicle", "tone": "check",
                      "text": f"An order under vehicle {contract.get('vehicle')}. The record does "
                              "not say which vehicle that is, so check whether you hold it."})

    if v and v.get("multiple"):
        facts.append({"label": "Where the re-bid appears", "tone": "check",
                      "text": "This is a multiple-award vehicle. Its orders are offered to the "
                              "holders directly and are usually not posted on SAM.gov."})
    vend = _day((v or {}).get("end_date"))
    if vend and end:
        if vend <= end:
            facts.append({"label": "Vehicle end", "tone": "warn",
                          "text": f"The vehicle itself ends {_nice_day(vend)}, on or before this "
                                  f"order ({_nice_day(end)}). The work may move to a new vehicle, "
                                  "which would be a separate competition to get onto."})
        else:
            facts.append({"label": "Vehicle end", "tone": "ok",
                          "text": f"The vehicle runs to {_nice_day(vend)}, after this order ends."})

    aside = (contract.get("set_aside") or "").strip()
    if not aside or aside.upper().startswith("NO SET ASIDE"):
        facts.append({"label": "Set-aside", "tone": "ok",
                      "text": "No set-aside last time: it was open to companies of any size or status."})
    else:
        types = ", ".join(company.get("business_types") or []) or "nothing on file"
        facts.append({"label": "Set-aside", "tone": "check",
                      "text": f"Last awarded as: {aside.title()}. Check you qualify for that today.",
                      "evidence": f"Your SAM.gov registration lists: {types}."})

    paid, biggest = contract.get("obligated"), company.get("largest_contract")
    if paid and biggest:
        fit = contract.get("size_fit")
        facts.append({
            "label": "Size", "tone": "ok" if fit == "fits" else "check",
            "text": (f"{_money(paid)} paid so far. Your largest contract is {_money(biggest)}"
                     + (", so this is within what you have run." if fit == "fits"
                        else ", so this is larger than anything you have run.")),
        })

    comp = (contract.get("competition") or "").strip()
    offers = contract.get("offers")
    if comp.upper().startswith("NOT COMPETED") or comp.upper().startswith("NOT AVAILABLE FOR COMP"):
        facts.append({"label": "Last competition", "tone": "warn",
                      "text": "Awarded without competition last time. A contract given to one "
                              "company directly is often renewed the same way."})
    elif comp or offers:
        said = comp.capitalize() if comp else "Competed"
        n = f" {offers} offer{'s' if offers != 1 else ''} received." if offers else ""
        tone = "check" if offers == 1 else "ok"
        note = " One offer means the current holder had no real competition." if offers == 1 else ""
        facts.append({"label": "Last competition", "tone": tone, "text": f"{said}.{n}{note}"})
    return facts


# ---- who to talk to -----------------------------------------------------------------------
def _office_of(agency_path: str | None) -> str:
    parts = [p.strip() for p in (agency_path or "").split("›") if p.strip()]
    return re.sub(r"\s*\(\d+\)\s*$", "", parts[-1]).lower() if parts else ""


def same_office(agency_path: str | None, office: str | None) -> bool:
    return bool(office) and _office_of(agency_path) == office.strip().lower()


def _name(raw: str | None) -> str | None:
    n = " ".join((raw or "").split())
    if not n:
        return None
    return n.title() if n.isupper() else n


def office_people(office: str | None, notices: list[dict]) -> list[dict]:
    """The people named as the contact on that office's SAM.gov notices, newest notice first.

    Public record, one row per address. They are who the office puts forward to industry, which
    is not the same as people the company knows: `known_by` is filled in separately.
    """
    seen: dict[str, dict] = {}
    for n in sorted(notices, key=lambda n: str(n.get("posted_date") or ""), reverse=True):
        email = (n.get("poc_email") or "").strip().lower()
        if "@" not in email or not same_office(n.get("agency"), office):
            continue
        if any(b in email.split("@", 1)[0] for b in _NO_REPLY):
            continue
        person = seen.setdefault(email, {"name": _name(n.get("poc_name")), "email": email,
                                         "notices": 0, "latest_notice": n.get("title"),
                                         "latest_on": str(n.get("posted_date") or "")[:10] or None,
                                         "known_by": []})
        person["notices"] += 1
    return list(seen.values())


def company_key(name: str | None) -> str:
    """The distinctive words of a company name, for matching it in the contact list:
    "OBXTEK INC" -> "obxtek", "Enterprise Resource Performance, LLC" -> "enterprise resource"."""
    words = [w for w in re.findall(r"[a-z0-9&]+", (name or "").lower()) if w not in _SUFFIXES]
    return " ".join(words[:2])


# ---- the rest of the page -----------------------------------------------------------------
def closest_past(contract: dict, past: list[dict], limit: int = 3) -> list[dict]:
    """The company's own contracts most like this one: same office first, then the same codes."""
    def score(a: dict) -> int:
        return ((4 if a.get("office") and a.get("office") == contract.get("office") else 0)
                + (2 if a.get("psc") and a.get("psc") == contract.get("psc") else 0)
                + (1 if a.get("naics") and a.get("naics") == contract.get("naics") else 0))

    ranked = sorted((a for a in past if score(a)), key=lambda a: (-score(a), -(a.get("obligated") or 0)))
    return [{"award_id": a.get("award_id"), "description": a.get("description"), "office": a.get("office"),
             "obligated": a.get("obligated"), "end_date": a.get("end_date"), "url": a.get("url"),
             "same_office": bool(a.get("office")) and a.get("office") == contract.get("office")}
            for a in ranked[:limit]]


def matching_notices(contract: dict, notices: list[dict], today: date, dismissed: set[str]) -> list[dict]:
    """Open notices from the same office for the same kind of work: candidates for the re-bid.

    The office alone is too wide (a large office posts dozens), so the notice must also share the
    contract's NAICS or service code.
    """
    out = []
    for n in notices:
        nid = str(n.get("_id") or n.get("id") or "")
        if nid in dismissed or not same_office(n.get("agency"), contract.get("office")):
            continue
        kind = (n.get("opp_type") or "").strip().lower()
        if kind not in BID_TYPES:
            continue
        deadline = _day(n.get("response_deadline"))
        if deadline and deadline < today:
            continue
        same_naics = bool(contract.get("naics")) and str(n.get("naics") or "") == contract.get("naics")
        same_psc = bool(contract.get("psc")) and str(n.get("psc_code") or "") == contract.get("psc")
        if not (same_naics or same_psc):
            continue
        out.append({"id": nid, "title": n.get("title"), "type": n.get("opp_type"),
                    "posted_date": str(n.get("posted_date") or "")[:10] or None,
                    "response_deadline": deadline.isoformat() if deadline else None,
                    "early": kind in EARLY, "link": n.get("link"),
                    "match": "NAICS and service code" if same_naics and same_psc
                             else "NAICS" if same_naics else "service code"})
    return sorted(out, key=lambda n: n.get("posted_date") or "", reverse=True)


_FORMS = {"inc": "Inc", "corp": "Corp", "co": "Co", "ltd": "Ltd", "llc": "LLC", "llp": "LLP", "lp": "LP"}


def company_name(text: str | None) -> str | None:
    """A company name written all in capitals, in title case: "CACI TECHNOLOGIES, LLC" ->
    "CACI Technologies, LLC". Short words that are not ordinary English stay in capitals."""
    t = " ".join((text or "").split())
    if not t or t != t.upper():
        return t or None
    out = []
    for word in t.split(" "):
        core = re.sub(r"[^A-Za-z0-9]", "", word).lower()
        if core in _FORMS:
            # "L.P." keeps its dots; "INC" becomes "Inc".
            out.append(word if "." in word.strip(".,") else word.lower().replace(core, _FORMS[core]))
        elif core in ("and", "of", "the", "for") and out:
            out.append(word.lower())
        elif len(core) <= 4 and core not in _SMALL or any(ch.isdigit() for ch in word):
            out.append(word)
        else:
            out.append(word.title())
    return " ".join(out)


# ---- has the re-bid already happened? -----------------------------------------------------
# Collecct looks for itself instead of telling the person to: every notice the office has
# published in the last year for this kind of work (open, closed or awarded), and every
# contract the office has started since for the same work. It reports what it found and how
# sure the match is. It never says "not out": only "nothing found", because an order under a
# vehicle is offered to the holders directly and leaves no public notice.

_STOP = {"this", "that", "with", "from", "have", "will", "shall", "under", "order", "task", "support",
         "services", "service", "contract", "contractor", "provide", "provides", "program", "project",
         "system", "systems", "management", "requirement", "requirements", "purpose", "accordance",
         "terms", "issued", "office", "army", "navy", "force", "department", "defense", "technical",
         "engineering", "base", "year", "option", "period", "effort", "efforts", "work", "other"}
_BUCKET = {"award notice": "award", "justification": "sole_source", "solicitation": "rebid",
           "combined synopsis/solicitation": "rebid", "sources sought": "early",
           "special notice": "early", "presolicitation": "early"}
SIMILAR = 0.4            # share of the shorter title's distinctive words found in the other
CHECK_DAYS = 365


def _words(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 4 and w not in _STOP}


def title_overlap(a: str | None, b: str | None) -> float:
    """How much two titles share, 0 to 1: the distinctive words of the shorter found in the other."""
    wa, wb = _words(a), _words(b)
    if len(wa) < 2 or len(wb) < 2:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def sort_notices(contract: dict, notices: list[dict], in_pipeline: dict[str, str]) -> list[dict]:
    """The office's notices as findings: what each one is, whether its name resembles the
    contract's, and whether it is already in the Pipeline. Most telling first."""
    seen: dict[str, dict] = {}
    for n in notices:
        nid = str(n.get("id") or "")
        kind = _BUCKET.get((n.get("type") or "").strip().lower())
        if not nid or not kind or nid in seen:
            continue
        seen[nid] = {**n, "id": nid, "kind": kind,
                     "similar": title_overlap(contract.get("description"), n.get("title")) >= SIMILAR,
                     "opportunity_id": in_pipeline.get(nid)}
    order = {"award": 0, "rebid": 1, "sole_source": 2, "early": 3}
    return sorted(seen.values(), key=lambda n: (not n["similar"], order[n["kind"]],
                                                -int((n.get("posted_date") or "0").replace("-", "") or 0)))


def sort_awards(contract: dict, awards: list[dict]) -> dict[str, list[dict]]:
    """Contracts the same office started since, for the same work: the current holder's first.

    A new contract to the current holder is very likely the follow-on. One to another company
    is only reported when it is of similar size or has a similar name: an office starts many
    contracts and most have nothing to do with this one.
    """
    office = (contract.get("office") or "").strip().lower()
    holder = (contract.get("recipient_uei") or "").upper()
    floor = 0.25 * float(contract.get("obligated") or 0)
    out: dict[str, list[dict]] = {"incumbent": [], "others": []}
    for a in awards:
        if a.get("key") == contract.get("key") or not office or (a.get("office") or "").strip().lower() != office:
            continue
        similar = title_overlap(contract.get("description"), a.get("description")) >= SIMILAR
        sized = floor > 0 and (a.get("obligated") or 0) >= floor
        row = {"id": a.get("key"), "award_id": a.get("award_id"), "recipient": company_name(a.get("recipient")),
               "start_date": a.get("start_date"), "end_date": a.get("end_date"), "obligated": a.get("obligated"),
               "title": pretty(a.get("description")), "url": a.get("url"), "similar": similar,
               # Enough like the old contract (in name or in size) to be its replacement. A small
               # contract on another subject to the same company is not.
               "likely": similar or sized}
        if holder and (a.get("recipient_uei") or "").upper() == holder:
            out["incumbent"].append(row)
        elif similar or sized:
            out["others"].append(row)
    for rows in out.values():
        rows.sort(key=lambda r: (not r["similar"], not r["likely"], -(r.get("obligated") or 0)))
    out["others"] = out["others"][:6]
    return out


def open_findings(pursuit: dict) -> dict:
    """The last check's findings, without the ones the person has ruled out."""
    check = pursuit.get("check") or {}
    gone = set(pursuit.get("notices_dismissed") or [])
    awards = check.get("awards") or {}
    return {
        "notices": [n for n in check.get("notices") or [] if n["id"] not in gone],
        "incumbent": [a for a in awards.get("incumbent") or [] if a["id"] not in gone],
        "others": [a for a in awards.get("others") or [] if a["id"] not in gone],
        "extended": check.get("extended"),
    }


def check_sentence(pursuit: dict, today: date) -> str:
    """One or two sentences: what the last check found, strongest thing first."""
    f = open_findings(pursuit)
    parts: list[str] = []
    if f["extended"]:
        parts.append(f"The contract was extended: it now ends {nice_day(f['extended'].get('to'))}.")
    likely = [a for a in f["incumbent"] if a["likely"]]
    if likely:
        a = likely[0]
        parts.append(f"The current holder has a new contract from this office ({a['award_id']}, "
                     f"{_money(a.get('obligated'))}, started {nice_day(a.get('start_date'))}). "
                     "That may be the follow-on.")
    elif f["incumbent"]:
        a = f["incumbent"][0]
        parts.append(f"The current holder has {_count(len(f['incumbent']), 'new contract')} from this "
                     f"office (the largest {_money(a.get('obligated'))}), much smaller than this one and "
                     "under a different name, so probably not the follow-on.")
    if not likely and any(a["similar"] for a in f["others"]):
        a = next(a for a in f["others"] if a["similar"])
        parts.append(f"A contract with a similar name went to {a['recipient'] or 'another company'} "
                     f"({a['award_id']}, started {nice_day(a.get('start_date'))}).")
    live = [n for n in f["notices"] if n["kind"] == "rebid" and n.get("active")]
    won = [n for n in f["notices"] if n["kind"] == "award" and n["similar"]]
    sole = [n for n in f["notices"] if n["kind"] == "sole_source" and n["similar"]]
    if won:
        parts.append(f"SAM.gov has an award notice with a similar name"
                     + (f", won by {company_name(won[0]['awardee'])}." if won[0].get("awardee") else "."))
    if sole:
        parts.append("The office published a justification for awarding similar work without competition.")
    if any(n["similar"] for n in live):
        parts.append("An open solicitation from this office has a similar name. It may be the re-bid.")
    elif live:
        parts.append(f"{_count(len(live), 'open solicitation')} from this office for this kind of work, "
                     "none with a similar name.")
    if not parts:
        rest = len(f["notices"])
        parts.append("Nothing that looks like the re-bid on SAM.gov or USAspending"
                     + (f" ({_count(rest, 'other notice')} from this office to look through)." if rest else "."))
    # Say so whenever nothing strong turned up: for a vehicle order, silence on SAM.gov is expected.
    strong = likely or f["extended"] or won or sole or any(n["similar"] for n in live) \
        or any(a["similar"] for a in f["others"])
    if not strong and ((pursuit.get("contract") or {}).get("vehicle_info") or {}).get("multiple"):
        parts.append("Orders under this vehicle go to its holders directly and are rarely on SAM.gov, "
                     "so ask the office.")
    return " ".join(parts)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def finding_ids(pursuit: dict) -> list[str]:
    """What is worth a card on Today: a contract that could be the replacement, or a notice
    whose name resembles the contract's."""
    f = open_findings(pursuit)
    ids = [a["id"] for a in f["incumbent"] if a["likely"]] + [a["id"] for a in f["others"] if a["similar"]]
    # A notice earns a card only when its name resembles the contract's. An office posts dozens
    # for the same code; those are listed on the pursuit, not pushed onto somebody's day.
    ids += [n["id"] for n in f["notices"] if n["similar"]]
    return sorted(ids)
