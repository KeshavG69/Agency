"""Market intelligence for one bid: who holds the work now, who else will bid, what the agency
pays for it, what the customer cares about, and how this company wins.

The Analyst's verdict answers "should we bid?". This answers "who are we up against, and how do
we beat them?". Two parts:

  1. Records, no model: the contracts this agency awarded for this kind of work (USAspending),
     and any contract whose record names this programme.
  2. One research agent: it reads those records and the solicitation, searches the records and
     the web for what is missing, and judges. It decides for itself which contract, if any, is
     the earlier one; "this is new work" is a valid answer.

Nothing the agent says about a contract is shown on its word. It points at an award by its key,
and the company, the money and the dates on screen are read from that record. A company or a
statement with no record and no web page the agent actually opened is marked unconfirmed.
"""
from __future__ import annotations

import json
import logging
import re
import statistics

from agno.agent import Agent

from agent.company_profile import company_context
from agent.pursuit import company_key, company_name, pretty, title_overlap
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from models.market import MarketIntel
from utils import usaspending
from utils.structured import run_structured

logger = logging.getLogger(__name__)

_SHOWN = 45          # award rows put in the brief
_SOURCE_CHARS = 120_000
_SEARCHES = 10

_INSTRUCTIONS = """You are a capture analyst. For one federal bid you work out who the company is up
against and how it wins. You are given the solicitation, the company's profile, and award records
from USAspending (real contracts, each with a `key`).

WORK IN THIS ORDER
1. THE EARLIER CONTRACT. Is this a re-bid of work someone does today? Read the solicitation for the
   signs (a named incumbent, a "follow-on", a transition-in period, a programme that has run for
   years). Search the award records for the programme's own name with search_awards. Decide:
   - found: one record is clearly this work (same programme, same office);
   - likely: a record probably is, and you say what is missing;
   - none: the solicitation describes new work (a new study, a first-time buy);
   - unknown: you could not tell.
   Never name a holder from memory or from a guess on a web page. No record, no holder.
2. WHO ELSE WILL BID. From the records: who wins this kind of work from this agency, and who won
   the earlier contract. Use award_details on the two or three that matter (how many offers were
   received and whether it was competed tell you how crowded the field is). At most six companies,
   each with the award keys that show it.
3. COMPARABLE CONTRACTS. The keys of the awards that are truly the same kind and size of work as
   this bid. These give the price range, so leave out the ones that merely share an industry code.
4. THE CUSTOMER. What this office cares about and how it buys: from the solicitation's own
   evaluation rules, from the pattern in the records (set-asides, contract types, how often it
   re-competes), and from the web (the agency's strategy, budget, oversight reports, news). Every
   web point carries the page's address, copied exactly from a search result.
5. HOW THIS COMPANY WINS. Three to five themes. Each ties something the customer wants to something
   this company has and a competitor lacks. Say plainly where the company is the weaker bidder.

RULES
- Refer to an award ONLY by its `key`, copied exactly, and only in the fields that ask for keys.
  Never write a key inside a sentence: name the company instead. Do not write amounts, dates or
  contract numbers yourself: they are read from the record.
- Plain words, short sentences. No marketing language.
- If the records are thin, say so. An empty list is better than a padded one.

Reply with ONLY a JSON object matching this schema (no prose, no code fences):
{schema}"""


def _line(a: dict) -> str:
    return (f"{a['key']} | {a.get('recipient')} | ${float(a.get('obligated') or 0):,.0f} | "
            f"{a.get('start_date')} to {a.get('end_date')} | {a.get('sub_agency') or a.get('agency')} | "
            f"{' '.join((a.get('description') or '').split())[:130]}")


def records(opp: dict) -> dict:
    """The record lookups that need no model: the agency's name at USAspending and what it
    awarded for this kind of work. Never raises: a lookup that fails leaves an empty list and a
    note, and the agent still has its own searches."""
    out = {"sub_agency": None, "similar": [], "note": None}
    try:
        out["sub_agency"] = usaspending.subtier_name(opp.get("agency") or "")
        if out["sub_agency"] and opp.get("naics"):
            out["similar"] = usaspending.similar_awards(out["sub_agency"], str(opp["naics"]), opp.get("psc_code"))
        elif not out["sub_agency"]:
            out["note"] = "The agency could not be matched to USAspending's list, so its past awards were not listed."
    except Exception as exc:  # noqa: BLE001
        logger.warning("Market records for %s: %s", opp.get("id"), exc)
        out["note"] = "USAspending could not be reached for this agency's past awards."
    return out


def price_range(awards: list[dict]) -> dict | None:
    """What the agency paid on the contracts judged comparable: low, middle and high of what has
    been obligated so far. None with fewer than three: two numbers are not a range."""
    paid = sorted(float(a["obligated"]) for a in awards if (a.get("obligated") or 0) > 0)
    if len(paid) < 3:
        return None
    return {"count": len(paid), "low": paid[0], "median": statistics.median(paid), "high": paid[-1]}


def research(organization_id: str, opp: dict, source_text: str, on_step=None) -> dict:
    """Research one bid. Returns the section as a dict ready to store (see `settle`)."""
    company, profile = company_context(organization_id)
    found = records(opp)
    seen: dict[str, dict] = {a["key"]: a for a in found["similar"] if a.get("key")}
    pages: set[str] = set()
    calls = {"web": 0}

    def search_awards(text: str, this_agency_only: bool = False) -> str:
        """Search USAspending for contracts whose record mentions these words, newest first: a
        programme's name finds the contract that ran it; a company's name finds what it won. Set
        this_agency_only to look only at the bid's own agency. Each line starts with the award's key."""
        if on_step:
            on_step("records", text)
        try:
            rows = usaspending.keyword_awards(text, found["sub_agency"] if this_agency_only else None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("search_awards %r: %s", text, exc)
            return "The award search failed. Work from what you have."
        seen.update({a["key"]: a for a in rows if a.get("key")})
        return "\n".join(_line(a) for a in rows) or "No contract record mentions that."

    def award_details(key: str) -> str:
        """More about one award, by its key: the office, whether it was competed and how many
        offers were received, the set-aside, the pricing type, the ceiling with all options, its
        last possible end date, and the vehicle it was ordered under."""
        if key not in seen:
            return "No such key. Use a key from a lookup result."
        try:
            d = usaspending.award_detail(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("award_details %s: %s", key, exc)
            return "That record could not be read."
        seen[key] = {**seen[key], "detail": d}
        return json.dumps(d, default=str)

    def search_web(query: str) -> str:
        """Search the web: the agency's strategy and budget for this programme, oversight reports,
        news about the earlier contract or a competitor. Returns pages with their address and text."""
        if calls["web"] >= _SEARCHES:
            return "Search limit reached. Decide from what you have."
        calls["web"] += 1
        if on_step:
            on_step("web", query)
        try:
            from utils.agno_tools import create_exa_web_search_tool

            out = create_exa_web_search_tool(num_results=5, text_length_limit=1500, find_similar=False,
                                             livecrawl="never").search_exa(query, num_results=5)
        except Exception:  # noqa: BLE001
            logger.warning("Market web search failed for %r", query[:80])
            return "The search failed. Don't report what you can't confirm."
        pages.update(u.rstrip(".,)\"'") for u in re.findall(r"https?://[^\s\"'<>\\]+", str(out)))
        return str(out)

    def build() -> Agent:
        return Agent(
            name="MarketIntel",
            model=get_chat_llm_agno(model=settings.MARKET_MODEL, max_tokens=24000, reasoning_effort="low",
                                    timeout=600),
            tools=[search_awards, award_details, search_web],
            instructions=_INSTRUCTIONS.format(schema=json.dumps(MarketIntel.model_json_schema())),
            additional_context=f"SOLICITATION FILES:\n{source_text[:_SOURCE_CHARS]}",
            tool_call_limit=30,
        )

    # The rows most likely to matter come first: those whose description shares words with the
    # bid's title, then the largest.
    ranked = sorted(found["similar"], key=lambda a: title_overlap(opp.get("title"), a.get("description")), reverse=True)
    brief = (
        f"BID: {opp.get('title')} ({opp.get('solicitation_number') or 'no number'})\n"
        f"AGENCY: {opp.get('agency')}\nNAICS: {opp.get('naics')}  SERVICE CODE: {opp.get('psc_code')}  "
        f"SET-ASIDE: {opp.get('set_aside') or 'none stated'}\n"
        f"THE COMPANY: {company}\n{profile}\n\n"
        f"WHAT THE BID/NO-BID ANALYST ALREADY SAID (its guesses are not facts):\n{opp.get('analyst_rationale') or 'nothing yet'}\n\n"
        + (f"CONTRACTS {found['sub_agency']} AWARDED UNDER THIS INDUSTRY CODE, last six fiscal years "
           f"({len(found['similar'])} found, {min(len(ranked), _SHOWN)} shown; key | company | obligated | dates | agency | description):\n"
           + "\n".join(_line(a) for a in ranked[:_SHOWN]) if ranked else
           f"NO PAST AWARDS WERE LISTED. {found['note'] or 'This agency awarded nothing under this industry code.'} "
           "Use search_awards.")
        + "\n\nResearch, decide, and return the JSON."
    )
    intel = run_structured(build, brief, MarketIntel, label=f"Market {str(opp.get('title'))[:40]}", max_attempts=2)
    return settle(intel, seen, pages, company, found)


def _award(a: dict) -> dict:
    d = a.get("detail") or {}
    return {"key": a["key"], "award_id": a.get("award_id"), "recipient": company_name(a.get("recipient")),
            "obligated": a.get("obligated"), "start_date": a.get("start_date"), "end_date": a.get("end_date"),
            "agency": a.get("sub_agency") or a.get("agency"), "url": a.get("url"),
            # "IGF::CT::IGF" is a filing tag some offices put before every description.
            "description": (pretty(re.sub(r"^\s*IGF::\w+::IGF\s*", "", a.get("description") or "", flags=re.I)) or "")[:200] or None,
            "offers": d.get("offers"), "competition": d.get("competition"), "set_aside": d.get("set_aside"),
            "ceiling": d.get("ceiling"), "potential_end_date": d.get("potential_end_date")}


def settle(intel: MarketIntel, seen: dict[str, dict], pages: set[str], company: str, found: dict) -> dict:
    """Turn the agent's answer into what is stored and shown. Every award it points at is read
    from the record it was found in; a key that no lookup returned is dropped. A holder with no
    record is not a holder. A competitor with neither a record nor a page the agent opened, and
    a statement citing a page it did not open, are kept but marked unconfirmed."""
    ours = company_key(company)

    def plain(text: str | None) -> str:
        """A sentence as a person reads it. The agent sometimes writes an award's long record
        key into its prose; it becomes the contract number and the company from the record."""
        def name(m: re.Match) -> str:
            a = seen.get(m.group(0).rstrip(".,;)"))
            tail = m.group(0)[len(m.group(0).rstrip(".,;)")):]
            return (f"{a.get('award_id')} ({company_name(a.get('recipient'))})" if a else "a contract on record") + tail
        return " ".join(re.sub(r"CONT_(?:AWD|IDV)_[A-Za-z0-9_\-]+[.,;)]*", name, text or "").split())

    def opened(url: str | None) -> str | None:
        u = (url or "").strip().rstrip(".,)")
        return u if u and (u in pages or any(u == a.get("url") for a in seen.values())) else None

    holder = {"status": intel.holder.status, "why": plain(intel.holder.why), "award": None}
    if intel.holder.status in ("found", "likely"):
        a = seen.get(intel.holder.award or "")
        if a:
            holder["award"] = _award(a)
            holder["ours"] = company_key(a.get("recipient")) == ours
        else:  # named on its word alone
            holder.update(status="unknown", why="No contract record was found for the earlier work.")

    competitors = []
    for c in intel.competitors[:6]:
        awards = [_award(seen[k]) for k in dict.fromkeys(c.awards) if k in seen][:4]
        name = awards[0]["recipient"] if awards else c.name.strip()
        if not name or company_key(name) == ours:
            continue
        url = opened(c.url)
        competitors.append({"name": name, "awards": awards, "why": plain(c.why), "strength": plain(c.strength),
                            "weakness": plain(c.weakness), "url": url, "verified": bool(awards or url),
                            "holder": bool(holder["award"] and company_key(holder["award"]["recipient"]) == company_key(name))})

    def points(rows, limit):
        return [{"text": plain(p.text), "url": opened(p.url), "verified": not p.url or bool(opened(p.url))}
                for p in rows[:limit] if p.text.strip()]

    comparable = [_award(seen[k]) for k in dict.fromkeys(intel.comparable) if k in seen][:12]
    return {"summary": plain(intel.summary), "holder": holder, "competitors": competitors,
            "comparable": comparable, "price": price_range(comparable),
            "customer": points(intel.customer, 6), "win": points(intel.win, 5),
            "agency": found.get("sub_agency"), "awards_looked_at": len(seen), "note": found.get("note")}


def for_planner(row: dict | None) -> str:
    """The section as text for the agent that settles the bid's plan, or "" when there is none.
    Given to the planner only, at the moment the plan is settled: it is not part of any document's
    mark, so researching the market again never makes a bid rewrite its documents."""
    if not row or row.get("status") != "ready":
        return ""
    h = row.get("holder") or {}
    a = h.get("award") or {}
    lines = ["\n\nMARKET INTELLIGENCE FOR THIS BID (use it to choose what to stress; it is background, not "
             "content). NEVER name another company in any document, never state how it performed, and never "
             "repeat a point marked UNCONFIRMED as fact.",
             f"Summary: {row.get('summary')}"]
    if a:
        lines.append(f"Earlier contract ({h.get('status')}): {a.get('recipient')}"
                     + (" (this company)" if h.get("ours") else "") + f", ends {a.get('end_date')}. {h.get('why')}")
    else:
        lines.append(f"Earlier contract: {h.get('status')}. {h.get('why')}")
    for c in row.get("competitors") or []:
        lines.append(f"- Likely bidder{'' if c.get('verified') else ' (UNCONFIRMED)'}: {c['name']}. "
                     f"Leans on: {c.get('strength') or 'not known'}. Can be beaten on: {c.get('weakness') or 'not known'}.")
    for p in row.get("customer") or []:
        lines.append(f"- The customer{'' if p.get('verified') else ' (UNCONFIRMED)'}: {p['text']}")
    for p in row.get("win") or []:
        lines.append(f"- How we win: {p['text']}")
    return "\n".join(lines)
