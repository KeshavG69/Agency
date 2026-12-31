"""The daily action plan — turning the pipeline into a to-do list.

WHAT THIS DOES. For every live pursuit it works out the ONE next thing a human owes it, and
schedules that thing BACKWARDS from the response deadline. A bid closing in three days
compresses its whole remaining chain onto today; one closing in a month contributes only its
first step, on the day that step's runway starts. Same pursuit, same steps — the deadline
decides which day each lands on and how loud it is.

WHY THERE IS NO MODEL HERE. The judgement was already made: the Analyst decided bid/no-bid,
priority and risk; the Relation agent picked the contacts. All that is left is "what is the
next step, and when is it due" — a state machine over fields we already store. An LLM here
would be slow, cost money per opportunity per day, and give two different answers on two
days for the same unchanged data. This is arithmetic; it should behave like arithmetic.

WHY IT IS SAFE TO RUN CONSTANTLY. Every write is an upsert on `dedupe_key`, and the planner
never overwrites a human's decision (see crm_store.upsert_action). So the beat run and the
half-dozen event-driven runs cannot duplicate, resurrect, or reschedule anything a person
has already dealt with.

Spec: docs/daily-action-plan.md
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from app.worker import celery_app
from auth.database import get_mongodb_client
from client.crm_store import get_crm_store
from bson import ObjectId

from models.action import dedupe_key

logger = logging.getLogger(__name__)

# How far ahead we bother writing rows. Beyond this a pursuit's next step is simply
# recomputed on the day it matters — there is no value in a row that says "in 40 days".
HORIZON_DAYS = 30

# A pursuit in one of these states owes nobody anything. Its open actions are expired.
TERMINAL_DECISIONS = ("No-Bid",)
TERMINAL_STAGES = ("Won", "Lost", "Submitted", "Cancelled", "No-Bid")

# The priority a deferred ("Watch") pursuit must reach before it costs a human a decision.
#
# WHY THIS EXISTS. Watch is the ANALYST deferring, not a request for a human ruling — and the
# agent queue already schedules a `recheck_opportunity` for every one of them. Without a floor,
# every deferral becomes a daily card: on Nexagen's real data that was 204 of them, against 8
# live Bids. That is the exact firehose this whole feature exists to remove, rebuilt inside the
# feature. The floor keeps the deferrals a person would actually want to overrule and lets the
# recheck quietly handle the rest.
DECIDE_PRIORITY_FLOOR = 55


def _utc_today() -> date:
    """Today in UTC. Never `date.today()` — that is the server's local date and can be a day
    ahead, which in a system scheduled in whole days moves every task by one."""
    return datetime.now(timezone.utc).date()


def _parse_day(value) -> Optional[date]:
    """A stored 'YYYY-MM-DD' (or datetime) as a date. None when absent or unparseable —
    a malformed deadline must degrade to 'no deadline', never crash the whole org's plan."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------
# The ladder
# ---------------------------------------------------------------------------------------
# Every pursuit walks the same chain. At any moment exactly one step is outstanding, and
# THAT is the action. `lead_days` is the RUNWAY the step needs — how many days before the
# deadline it should be finished by — not how long it takes. It is cumulative, not additive:
# `analyze` at 21 means "an unread bid closing in three weeks is due today", because 21 days
# is what the whole remaining chain needs, not what reading it needs.


@dataclass(frozen=True)
class Step:
    kind: str
    lead_days: int
    # Days-left below which this step's remaining chain genuinely cannot be delivered. 0 =
    # never infeasible: a call or a submission with two days left is urgent, not impossible.
    min_runway: int
    pending: Callable[[dict, dict], bool]
    title: Callable[[dict, dict], str]
    reason: Callable[[dict, dict], str]


def _name(opp: dict) -> str:
    return (opp.get("title") or "this opportunity").strip()


def _short(opp: dict, limit: int = 60) -> str:
    """The title, trimmed for a card headline. Solicitation titles run to 120+ characters."""
    t = _name(opp)
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _agency_label(opp: dict) -> str:
    """A recognisable agency name for a card headline.

    SAM.gov stores a full breadcrumb — "HOMELAND SECURITY, DEPARTMENT OF › U.S. COAST GUARD ›
    SFLC PROCUREMENT BRANCH 1(00080)" — which is unreadable in a title. The SECOND segment is
    the one a person recognises: the department alone is too broad, the office code too
    obscure. The trailing "(00080)" is an internal office id, never useful here.
    """
    parts = [p.strip() for p in (opp.get("agency") or "").split("›") if p.strip()]
    if not parts:
        return ""
    label = parts[1] if len(parts) > 1 else parts[0]
    return re.sub(r"\s*\(\d+\)\s*$", "", label)


def _at_agency(opp: dict) -> str:
    label = _agency_label(opp)
    return f" at {label}" if label else ""


def _person(name: str) -> str:
    """SAM.gov shouts every POC name in caps. Softened only when it IS all-caps, so a name
    with real internal capitals ("McBride", "DeLuca") is never mangled."""
    return name.title() if name.isupper() else name


def _verdict_line(opp: dict) -> str:
    """The Analyst's own words, compressed to one line — the rep should not have to open the
    record to know why this is in front of them."""
    bits = []
    if opp.get("priority_score") is not None:
        p = opp["priority_score"]
        # A word, as the screens say it (frontend lib/priority.ts): the same cut-offs as the Analyst's bands.
        bits.append(("high" if p >= 80 else "medium" if p >= 55 else "low" if p >= 35 else "very low") + " priority")
    if opp.get("risk_level"):
        bits.append(f"{opp['risk_level'].lower()} risk")
    blockers = [f for f in (opp.get("risk_factors") or []) if f.get("severity") == "blocker"]
    if blockers:
        bits.append(f"blocker: {blockers[0].get('note') or 'see the analysis'}")
    return "Analyst: " + ", ".join(bits) if bits else "The Analyst has flagged this one."


def _primary_contact(ctx: dict) -> dict | None:
    contacts = ctx.get("contacts") or []
    return contacts[0] if contacts else None


def _contact_label(ctx: dict) -> str:
    c = _primary_contact(ctx)
    if not c:
        return "the customer"
    return _person(c.get("name") or "") or c.get("email") or "the customer"


def _call_pending(opp: dict, ctx: dict) -> bool:
    """Somebody owes the customer a call: either the Analyst raised one and it is still
    Planned, or capture finished and nobody has spoken to them at all. Needs a contact — a
    'call' action with nobody to call is a card the rep cannot act on."""
    if not ctx.get("contacts"):
        return False
    calls = ctx.get("calls") or []
    if any((c.get("status") or "Planned") == "Planned" for c in calls):
        return True
    return bool(opp.get("captured_at")) and not calls


def added_by_person(o: dict) -> bool:
    """Pasted as a link or uploaded by someone, not found by the daily scan."""
    return bool(o.get("added_by")) or o.get("source") == "manual"


def _committed(o: dict, c: dict) -> bool:
    """A person has said "we are bidding this": they added it themselves, approved capture, or
    the proposal work has already started. The Analyst's Bid verdict alone is an opinion."""
    return added_by_person(o) or bool(o.get("capture_approved")) or bool(c.get("items"))


def _writes(c: dict) -> list[dict]:
    """The checklist lines Collecct writes (the same rule as the bid page's step bar)."""
    return [i for i in c.get("items") or []
            if (i.get("production") or "write") == "write"
            or (i.get("production") == "sign" and i.get("gen_status"))]


def _built(c: dict) -> bool:
    """The documents have been written and reviewed at least once."""
    return bool((c.get("package") or {}).get("grades"))


def _building(c: dict) -> bool:
    return (c.get("package") or {}).get("status") == "building"


def _to_fix(c: dict) -> int:
    """Things in the drafts that could get the offer rejected."""
    return sum(((g.get("summary") or {}).get("could_disqualify") or 0)
               for g in (c.get("package") or {}).get("grades") or [])


def _not_written(c: dict) -> list[str]:
    return [t for t in (c.get("package") or {}).get("not_written") or [] if t]


def _price_lines(c: dict) -> list[dict]:
    return [i for i in c.get("items") or [] if i.get("production") == "price"]


def _price_pending(o: dict, c: dict) -> bool:
    lines = _price_lines(c)
    states = {(i.get("pricing") or {}).get("status") for i in lines}
    return bool(lines) and "priced" not in states and not states & {"queued", "pricing"}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _fix_reason(o: dict, c: dict) -> str:
    fix, missing = _to_fix(c), _not_written(c)
    parts = []
    if fix:
        parts.append(f"{_plural(fix, 'thing', 'things')} in the drafts could get this offer rejected")
    if missing:
        parts.append(f"{_plural(len(missing), 'document was', 'documents were')} not written")
    return "; ".join(parts).capitalize() + ". Fix this before sending."


# THE STEPS FOLLOW THE BID PAGE (Decide, Read, Write, Review, Price, Send — frontend BidSteps).
# They used to stop at capture: this ladder predates Collecct writing proposals, so a bid with
# all twelve documents written and no price still read "Approve capture", and a bid a person
# added went silent once its call was ticked off (its "submit" waited on a capture run that
# never happens for such a bid).
STEPS: tuple[Step, ...] = (
    Step(
        kind="analyze", lead_days=21, min_runway=5,
        pending=lambda o, c: (not o.get("bid_decision") and not o.get("ingesting")
                              and not c.get("items")),
        title=lambda o, c: f"Analyse “{_short(o)}”",
        reason=lambda o, c: "Nobody has read this yet — it needs a bid/no-bid read before "
                            "anything else can happen.",
    ),
    Step(
        # A bid a person added is going ahead whatever the Analyst called it.
        kind="decide", lead_days=18, min_runway=4,
        pending=lambda o, c: o.get("bid_decision") == "Watch" and not _committed(o, c)
                             and (o.get("priority_score") or 0) >= DECIDE_PRIORITY_FLOOR,
        title=lambda o, c: f"Decide bid / no-bid — “{_short(o)}”",
        reason=lambda o, c: f"{_verdict_line(o)} — the Analyst stopped short of a call and "
                            f"wants a human on it.",
    ),
    Step(
        # The go-ahead on a bid the Analyst recommended. Not asked once someone has started the
        # proposal: writing the documents is a louder yes than a button.
        kind="approve_capture", lead_days=14, min_runway=3,
        pending=lambda o, c: o.get("bid_decision") == "Bid" and not _committed(o, c),
        title=lambda o, c: f"Approve capture on “{_short(o)}”",
        reason=lambda o, c: f"{_verdict_line(o)} — capture is waiting on your go-ahead.",
    ),
    Step(
        kind="retry_capture", lead_days=12, min_runway=3,
        pending=lambda o, c: bool(o.get("capture_failed_at")) and not c.get("items"),
        title=lambda o, c: f"Retry capture on “{_short(o)}”",
        reason=lambda o, c: f"The capture run failed: {(o.get('capture_error') or '')[:120] or 'no detail recorded'}",
    ),
    Step(
        kind="read_solicitation", lead_days=12, min_runway=3,
        pending=lambda o, c: _committed(o, c) and not c.get("items"),
        title=lambda o, c: f"Read the solicitation for “{_short(o)}”",
        reason=lambda o, c: "The files have not been read yet. Open the bid and Collecct lists "
                            "every document the response needs.",
    ),
    Step(
        kind="write_documents", lead_days=10, min_runway=2,
        pending=lambda o, c: bool(_writes(c)) and not _built(c) and not _building(c),
        title=lambda o, c: f"Write the documents for “{_short(o)}”",
        reason=lambda o, c: (
            f"{sum(1 for i in _writes(c) if i.get('gen_status') == 'written')} of "
            f"{_plural(len(_writes(c)), 'document', 'documents')} written. Collecct writes and "
            f"checks the rest in one run."),
    ),
    Step(
        kind="fix_review", lead_days=6, min_runway=0,
        pending=lambda o, c: _built(c) and not _building(c) and bool(_to_fix(c) or _not_written(c)),
        title=lambda o, c: f"Fix the review findings on “{_short(o)}”",
        reason=_fix_reason,
    ),
    Step(
        kind="price_bid", lead_days=4, min_runway=0,
        pending=lambda o, c: _built(c) and _price_pending(o, c),
        title=lambda o, c: f"Price “{_short(o)}”",
        reason=lambda o, c: "The documents are written but the bid has no price yet.",
    ),
    Step(
        kind="submit", lead_days=3, min_runway=0,
        pending=lambda o, c: _built(c) and not _building(c) and o.get("stage") != "Submitted",
        title=lambda o, c: f"Download and send — “{_short(o)}”",
        reason=lambda o, c: "The documents are written, checked and priced. Download them and "
                            "send the response.",
    ),
)

# Work on a bid that runs BESIDE the steps above, each on its own card. They used to be steps,
# and because a bid shows one step at a time, an open call hid "write the documents".
SIDE_STEPS: tuple[Step, ...] = (
    Step(
        kind="call", lead_days=10, min_runway=0,
        pending=_call_pending,
        title=lambda o, c: f"Call {_contact_label(c)}{_at_agency(o)}",
        reason=lambda o, c: (
            f"About “{_short(o, 70)}”. "
            + ("Capture is done — the customer call is the next move."
               if o.get("captured_at") else
               ((c.get("calls") or [{}])[0].get("talking_point") or
                "The Analyst raised this call."))
        ),
    ),
    Step(
        kind="review_docs", lead_days=7, min_runway=0,
        pending=lambda o, c: bool(o.get("captured_at")) and c.get("documents", 0) > 0
                             and not o.get("capture_reviewed_at"),
        title=lambda o, c: f"Review the capture documents for “{_short(o)}”",
        reason=lambda o, c: f"Capture produced {c.get('documents', 0)} document(s) that "
                            f"nobody has looked at.",
    ),
)
SIDE_KINDS: tuple[str, ...] = tuple(s.kind for s in SIDE_STEPS)


def _bid(o: dict) -> bool:
    return o.get("bid_decision") == "Bid"


def _vehicle(o: dict) -> str:
    return f" under {o['contract_vehicle']}" if o.get("contract_vehicle") else ""


# The GSA quote flow (Organisation settings → Task flow → "Quick quote"). A schedule holder's
# eBuy RFQ is open for a week or two, is answered against rates already on contract, and has
# no customer call or capture pack — so the DoD ladder above is the wrong shape twice over:
# wrong steps, and lead times (21 days to analyse) longer than the whole RFQ is open.
#
# After the decision, every step is a piece of human work that only the person doing it can
# say is finished, so each stays pending until it is ticked off ("Done" blocks it, exactly like
# a dismissed call above) and ticking it raises the next one straight away (routers/actions.py).
GSA_STEPS: tuple[Step, ...] = (
    Step(
        kind="analyze", lead_days=10, min_runway=3,
        pending=lambda o, c: not o.get("bid_decision") and not o.get("ingesting"),
        title=lambda o, c: f"Review the RFQ — “{_short(o)}”",
        reason=lambda o, c: "New RFQ — get the bid/no-bid read before anything else.",
    ),
    Step(
        # An RFQ someone uploaded by hand was uploaded on purpose, so its Watch is always a
        # decision owed. Feed notices (SAM.gov) keep the DoD ladder's priority floor — without
        # it, switching an org with a SAM.gov backlog to this flow put 100+ cards on one day.
        kind="decide", lead_days=8, min_runway=2,
        pending=lambda o, c: o.get("bid_decision") == "Watch" and (
            o.get("source") == "manual"
            or (o.get("priority_score") or 0) >= DECIDE_PRIORITY_FLOOR),
        title=lambda o, c: f"Decide bid / no-bid — “{_short(o)}”",
        reason=lambda o, c: f"{_verdict_line(o)} — the read stopped short of a call.",
    ),
    Step(
        kind="check_requirements", lead_days=7, min_runway=2,
        pending=lambda o, c: _bid(o) and not o.get("requirements_approved_at"),
        title=lambda o, c: f"Check what “{_short(o)}” requires",
        reason=lambda o, c: "Review the list of required documents, then build the whole package "
                            "from it — one missed form can disqualify the quote.",
    ),
    Step(
        kind="get_pricing", lead_days=5, min_runway=1,
        pending=lambda o, c: _bid(o),
        title=lambda o, c: f"Price “{_short(o)}”",
        reason=lambda o, c: f"Build the price{_vehicle(o)} — labor categories, hours and rates.",
    ),
    Step(
        kind="write_quote", lead_days=4, min_runway=1,
        pending=lambda o, c: _bid(o),
        title=lambda o, c: f"Write the quote for “{_short(o)}”",
        reason=lambda o, c: "Draft the technical response and assemble the price sheet.",
    ),
    Step(
        kind="final_check", lead_days=2, min_runway=0,
        pending=lambda o, c: _bid(o),
        title=lambda o, c: f"Final check — “{_short(o)}”",
        reason=lambda o, c: "Check page limits, required forms, file names and the submission "
                            "method against the RFQ.",
    ),
    Step(
        kind="submit", lead_days=1, min_runway=0,
        pending=lambda o, c: _bid(o) and o.get("stage") != "Submitted",
        title=lambda o, c: f"Submit the quote — “{_short(o)}”",
        reason=lambda o, c: "Everything is ready. Get it in.",
    ),
)

FLOWS: dict[str, tuple[Step, ...]] = {"capture": STEPS, "gsa_quote": GSA_STEPS}

STEPS_BY_KIND = {s.kind: s for s in STEPS}
# Every chain step of EVERY flow. `reply_mail` is deliberately not in it: it hangs off an
# opportunity but is not a stage of one, so the planner's "the chain moved on, close the rest"
# sweep must not reach it. A customer's question does not become answered because capture got
# approved. All flows' kinds are included so switching an org's flow closes the old flow's cards.
CHAIN_KINDS: tuple[str, ...] = tuple(dict.fromkeys(s.kind for flow in FLOWS.values() for s in flow))
# How long an undated notice stays on the list. A notice with no response date has no clock, so
# its card was due "today" every day for ever (five parts orders, on real data, for months).
UNDATED_DAYS = 60
# The GSA steps that only a human can finish — ticking one off replans at once.
GSA_MANUAL_KINDS: frozenset[str] = frozenset(
    {"check_requirements", "get_pricing", "write_quote", "final_check"})


def next_step(opp: dict, ctx: dict, blocked: set[str],
              steps: tuple[Step, ...] = STEPS) -> Optional[Step]:
    """The one thing this pursuit owes right now. `blocked` are steps a human already closed
    by hand — skipped, so dismissing a call moves the pursuit on instead of bringing the same
    card back tomorrow."""
    for step in steps:
        if step.kind in blocked:
            continue
        if step.pending(opp, ctx):
            return step
    return None


# ---------------------------------------------------------------------------------------
# The scheduler
# ---------------------------------------------------------------------------------------


def schedule(step: Step, deadline: Optional[date], today: date) -> tuple[str, str, bool]:
    """(due_on, urgency, infeasible) — the backward scheduling rule, and the whole point.

        days_left <= lead  ->  we are inside the window; it is due TODAY
        days_left >  lead  ->  it can wait; it surfaces on (deadline - lead)

    with no deadline meaning "no clock on it, so do the cheap step now". Urgency is how much
    slack is left against that runway, so an untouched task gets louder every morning without
    anybody bookkeeping it.
    """
    if deadline is None:
        return today.isoformat(), "normal", False

    days_left = (deadline - today).days
    due = today if days_left <= step.lead_days else deadline - timedelta(days=step.lead_days)

    # Urgency is the FRACTION of the runway left, not days of slack. Days of slack sounds
    # right and isn't: `decide` needs 18 days of runway and most solicitations close inside
    # 30, so every single deferral came out "critical" — 30 of them in one day on real data.
    # A word that describes everything describes nothing. As a fraction, a bid with a third
    # of its runway gone reads the same whether the step needs three weeks or three days.
    ratio = days_left / step.lead_days if step.lead_days else 0
    if ratio <= 0.34:
        urgency = "critical"
    elif ratio <= 0.67:
        urgency = "high"
    else:
        urgency = "normal"

    infeasible = step.min_runway > 0 and days_left < step.min_runway
    return due.isoformat(), urgency, infeasible


def _infeasible_reason(step: Step, deadline: Optional[date], today: date) -> str:
    days = (deadline - today).days if deadline else 0
    when = "closes today" if days <= 0 else f"closes in {days} day{'s' if days != 1 else ''}"
    return (f"This {when} and it is still only at “{step.kind.replace('_', ' ')}”. "
            f"Realistically it cannot be delivered — drop it, or escalate if it matters.")


# ---------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------


# Steps that remain worth doing after the solicitation has closed.
#
# The rest of the ladder is pre-submission: once the response date is gone you cannot
# analyse, decide, approve capture or submit your way back into a closed competition, so
# those steps expire with the deadline and stop asking. These two do not expire, because
# the deadline passing does not undo them:
#
#   call        — the customer relationship outlives one solicitation. A contracting
#                 officer you were about to speak to is still worth speaking to, and the
#                 next requirement from that office is the actual return on the call.
#   review_docs — capture already ran and produced deliverables. Nobody has read them.
#                 Expiring that is throwing away work that was already paid for.
POST_CAPTURE_KINDS: frozenset[str] = frozenset(SIDE_KINDS)


def _is_terminal(opp: dict, today: date) -> bool:
    """Whether the pursuit is over for ALL purposes.

    A terminal stage (Won / Lost / Submitted / No-Bid) ends everything. So does the Analyst's
    No-Bid, except on a bid a person added: that one is going ahead whatever the Analyst called
    it, exactly as its own page says. A passed deadline deliberately does NOT end everything:
    it ends the steps only, and the side work (a call, unread capture documents) carries on.
    """
    if opp.get("stage") in TERMINAL_STAGES:
        return True
    return opp.get("bid_decision") in TERMINAL_DECISIONS and not added_by_person(opp)


def _stale_undated(opp: dict, ctx: dict, today: date) -> bool:
    """A notice with no response date that nobody has committed to, posted long ago."""
    if _parse_day(opp.get("response_deadline")) or _committed(opp, ctx):
        return False
    posted = _parse_day(opp.get("posted_date"))
    return posted is not None and (today - posted).days > UNDATED_DAYS


def _deadline_passed(opp: dict, today: date) -> bool:
    deadline = _parse_day(opp.get("response_deadline"))
    return deadline is not None and deadline < today


def _users_by_email(organization_id: str) -> dict[str, str]:
    """email -> user id, for the org. Triage cards are keyed by mailbox address but actions
    are assigned by user id (mirroring an opportunity's own `assigned_to`)."""
    db = get_mongodb_client().get_database()
    # Membership stores organization_id as an ObjectId (auth/crud.py), while every caller here
    # holds it as the string it arrived as on the JWT. Querying the string matched NOBODY, so
    # every off-chain action was written with `assigned_to: []` — and an unassigned action is
    # visible to the whole org (see crm_store._action_visibility). For a relationship nudge
    # that meant one rep's "Message Dave" card appeared on a colleague's Today, and whoever
    # tapped it sent from THEIR mailbox. Match either representation.
    ids: list = [organization_id]
    try:
        ids.append(ObjectId(str(organization_id)))
    except Exception:  # noqa: BLE001 — a non-ObjectId org id is fine; the string form stands
        pass
    cursor = db["users"].find(
        {"organizations.organization_id": {"$in": ids}}, {"_id": 1, "email": 1},
    )
    return {(u.get("email") or "").lower(): str(u["_id"]) for u in cursor if u.get("email")}


def _proposal_state(organization_id: str) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    """Where each bid's proposal stands: its checklist lines and its package, by opportunity.

    Two queries for the whole org, reading only the few fields the steps look at. Only bids
    somebody has started on have either, so this is dozens of small records, not thousands.
    """
    from client.mongo import mongo_db

    db = mongo_db()
    checklists: dict[str, list[dict]] = {}
    for d in db["proposal_requirements"].find(
            {"organization_id": organization_id},
            {"opportunity_id": 1, "items.production": 1, "items.gen_status": 1,
             "items.pricing.status": 1, "items.replaced_by_package": 1}):
        checklists[str(d.get("opportunity_id"))] = [
            i for i in d.get("items") or [] if not i.get("replaced_by_package")]
    packages: dict[str, dict] = {}
    for d in db["bid_packages"].find(
            {"organization_id": organization_id},
            {"opportunity_id": 1, "status": 1, "not_written": 1,
             "grades.summary.could_disqualify": 1}):
        packages[str(d.get("opportunity_id"))] = d
    return checklists, packages


def plan_for_org(organization_id: str) -> dict:
    """Recompute one org's action plan. Idempotent — safe to call as often as you like.

    Reads are batched into a handful of queries and the close-outs into one write per outcome,
    because this runs over EVERY pursuit in the org: the per-opportunity version of the same
    logic was three reads and a write each, which on a few thousand pursuits is ten thousand
    round trips for a job that should be a few dozen.
    """
    from utils.org_settings import org_settings

    crm = get_crm_store()
    today = _utc_today()
    horizon = today + timedelta(days=HORIZON_DAYS)
    steps = FLOWS[org_settings(organization_id)["task_flow"]]

    crm.unsnooze_due_actions(organization_id)

    opps = crm.list_for_planning(organization_id)
    ids = [o["id"] for o in opps]
    calls_by_opp = crm.calls_by_opportunity(ids)
    doc_counts = crm.document_counts(ids)
    closed_by_opp = crm.closed_action_kinds(organization_id)
    checklists, packages = _proposal_state(organization_id)
    side_steps = SIDE_STEPS if steps is STEPS else ()

    terminal: list[str] = []      # over for every purpose: all cards expire
    chain_dead: list[str] = []    # past the response date: the steps expire, side work stays
    no_step: list[str] = []
    by_step: dict[str, list[str]] = {}
    plans: list[dict] = []
    side_live: list[str] = []     # dedupe keys of side cards still owed

    def row(step: Step, opp: dict, ctx: dict, deadline: Optional[date]) -> Optional[dict]:
        """The card for one step of one pursuit, or None when it is too far out to write."""
        due_on, urgency, infeasible = schedule(step, deadline, today)
        if date.fromisoformat(due_on) > horizon:
            return None  # it gets written on its day
        return {
            "dedupe_key": dedupe_key(organization_id, step.kind, opp["id"]),
            "organization_id": organization_id,
            "assigned_to": opp.get("assigned_to") or [],
            "kind": step.kind,
            "opportunity_id": opp["id"],
            "contact_email": (_primary_contact(ctx) or {}).get("email")
                             if step.kind == "call" else None,
            "ref_id": None,
            "title": step.title(opp, ctx),
            "reason": _infeasible_reason(step, deadline, today) if infeasible
                      else step.reason(opp, ctx),
            "due_on": due_on,
            "hard_deadline": deadline.isoformat() if deadline else None,
            "urgency": urgency,
            "infeasible": infeasible,
        }

    for opp in opps:
        opp_id = opp["id"]

        if _is_terminal(opp, today):
            terminal.append(opp_id)
            continue

        ctx = {
            "calls": calls_by_opp.get(opp_id, []),
            "documents": doc_counts.get(opp_id, 0),
            "contacts": crm.call_contacts(opp),
            "items": checklists.get(opp_id, []),
            "package": packages.get(opp_id),
        }
        blocked = closed_by_opp.get(opp_id, set())
        deadline = _parse_day(opp.get("response_deadline"))

        # Side work: each on its own card, never in the way of the steps, and still worth doing
        # after the response date (the relationship outlives one solicitation).
        # Only on a bid somebody has committed to, and not one that closed months ago: a call
        # about a competition that ended in July is not today's work in December. As steps they came after "approve capture",
        # and without that gate every call the Analyst ever suggested on a notice nobody
        # pursued comes back as a card (34 of them, on real data, on bids closed for months).
        long_closed = deadline is not None and (today - deadline).days > UNDATED_DAYS
        for side in side_steps if _committed(opp, ctx) and not long_closed else ():
            if side.kind in blocked or not side.pending(opp, ctx):
                continue
            side_live.append(dedupe_key(organization_id, side.kind, opp_id))
            card = row(side, opp, ctx, deadline)
            if card:
                plans.append(card)

        if _deadline_passed(opp, today):
            chain_dead.append(opp_id)   # you cannot write your way back into a closed competition
            continue
        step = None if _stale_undated(opp, ctx, today) else next_step(opp, ctx, blocked, steps)
        if step is None:
            no_step.append(opp_id)
            continue

        card = row(step, opp, ctx, deadline)
        # An impossible pursuit is only worth a person's attention if we had COMMITTED to it.
        # Walking away from a live Bid is a real decision and belongs on the list; a notice the
        # Analyst deferred and which then quietly ran out of runway is not news, and 49 cards
        # reading "this cannot be delivered, drop it" is not a day's work plan.
        if card and card["infeasible"] and opp.get("bid_decision") != "Bid" and not _committed(opp, ctx):
            no_step.append(opp_id)
            continue
        by_step.setdefault(step.kind, []).append(opp_id)
        if card:
            plans.append(card)

    # The chain has moved on (or run out): anything else still open on these pursuits is
    # stale bookkeeping, and auto-closing it is what stops the rep ticking off work the
    # system can already see is done. Scoped to CHAIN_KINDS so the side cards and an off-chain
    # `reply_mail` sitting on the same pursuit are never swept up with it.
    expired = crm.close_actions(organization_id, terminal, status="expired")
    expired += crm.close_actions(organization_id, chain_dead, status="expired", kinds=list(CHAIN_KINDS))
    crm.close_actions(organization_id, no_step, status="done", kinds=list(CHAIN_KINDS))
    for kind, kind_ids in by_step.items():
        crm.close_actions(
            organization_id, kind_ids, status="done",
            kinds=[k for k in CHAIN_KINDS if k != kind],
        )
    # Also when this org's flow has no side work: that closes cards left from another flow.
    crm.close_stale_actions(organization_id, list(SIDE_KINDS), side_live)

    crm.upsert_actions(plans)

    replies = _plan_mail_replies(organization_id, today)
    nudges = _plan_relationship_nudges(organization_id, today)
    contract_work = 0
    try:
        contract_work = _plan_contract_work(organization_id, today)
    except Exception:  # noqa: BLE001 — contracts must never cost an org its pursuit plan
        logger.exception("contract planning failed for org %s", organization_id)
    nudges += contract_work  # counted with the other off-chain rows in the totals below
    try:
        from client.pursuit_service import plan_cards

        nudges += plan_cards(organization_id, today)   # contracts being pursued before their RFP
    except Exception:  # noqa: BLE001 — same rule as contracts
        logger.exception("pursuit planning failed for org %s", organization_id)
    logger.info(
        "action plan: org %s — %d actions written (%d replies, %d relationship), %d expired",
        organization_id, len(plans) + replies + nudges, replies, nudges, expired,
    )
    return {"organization_id": organization_id, "written": len(plans) + replies + nudges,
            "expired": expired}


def _plan_mail_replies(organization_id: str, today: date) -> int:
    """Off-chain: a customer wrote and is waiting.

    Always due today — a question from the customer does not wait for a runway to open. It is
    `high` when it is attached to a pursuit closing inside a fortnight, because that is when
    a slow reply actually costs something.
    """
    crm = get_crm_store()
    by_email = _users_by_email(organization_id)
    plans: list[dict] = []
    cards = crm.list_open_mail_triage(organization_id)
    # The two fields a card needs from its bid, for all cards in one query. One full record per
    # card (document text and all) was a round trip each.
    opps = crm.opportunities_by_id(organization_id, [c.get("opportunity_id") or "" for c in cards],
                                   ("title", "response_deadline"))
    for card in cards:
        opp = opps.get(str(card.get("opportunity_id") or "")) or {}
        deadline = _parse_day(opp.get("response_deadline"))
        days_left = (deadline - today).days if deadline else None
        owner = by_email.get((card.get("employee_email") or "").lower())
        sender = card.get("sender_name") or card.get("sender_email") or "a customer"

        plans.append({
            "dedupe_key": dedupe_key(organization_id, "reply_mail", None, card["id"]),
            "organization_id": organization_id,
            "assigned_to": [owner] if owner else [],
            "kind": "reply_mail",
            "opportunity_id": card.get("opportunity_id"),
            "contact_email": card.get("sender_email"),
            "ref_id": card["id"],
            "title": f"Reply to {sender}",
            "reason": f"“{(card.get('subject') or 'no subject').strip()[:80]}” — "
                      + (f"about “{_short(opp, 60)}”, which closes in {days_left} days."
                         if days_left is not None and days_left >= 0
                         else "they are waiting on us."),
            "due_on": today.isoformat(),
            "hard_deadline": deadline.isoformat() if deadline else None,
            "urgency": "high" if days_left is not None and 0 <= days_left <= 14 else "normal",
            "infeasible": False,
        })
    crm.upsert_actions(plans)
    return len(plans)


def _plan_relationship_nudges(organization_id: str, today: date) -> int:
    """Off-chain: the relationship engine has a drafted outreach waiting.

    These are NOT tied to a pursuit — they come from the nightly relationship sweep
    (tasks/relationship_tasks.py), one open nudge per row. Always due today; `normal` urgency
    (a relationship touch is important, not time-critical the way a customer's question is).
    The draft + its evidence live on the nudge; the card reads them via `ref_id`.
    """
    from client.nudge_store import get_nudge_store

    crm = get_crm_store()
    by_email = _users_by_email(organization_id)
    plans: list[dict] = []
    for n in get_nudge_store().open_for_org(organization_id):
        owner = by_email.get((n.get("owner_email") or "").lower())
        name = n.get("contact_name") or n.get("contact_email") or "a contact"
        is_personal = n.get("kind") == "relationship_personal"
        plans.append({
            "dedupe_key": dedupe_key(organization_id, n["kind"], None, n["id"]),
            "organization_id": organization_id,
            "assigned_to": [owner] if owner else [],
            "kind": n["kind"],
            "opportunity_id": None,
            "contact_email": n.get("contact_email"),
            "ref_id": n["id"],
            "title": (f"Message {name}" if is_personal else f"Reach out to {name}"),
            "reason": n.get("reason") or "",
            "due_on": today.isoformat(),
            "hard_deadline": None,
            "urgency": "normal",
            "infeasible": False,
        })
    crm.upsert_actions(plans)
    return len(plans)


# A deliverable lands on the list this many days before it's due (sooner if already late).
DELIVERABLE_RUNWAY_DAYS = 5
# Contract-end warnings: one card at each threshold, the nearest one reached.
CONTRACT_END_THRESHOLDS = (120, 60, 30)
CONTRACT_KINDS = ["deliverable_due", "contract_ending"]


def _plan_contract_work(organization_id: str, today: date) -> int:
    """Off-chain: the work a WON contract owes. Not tied to a pursuit; ref_id = contract id.

    First rolls every recurring deliverable forward (the next few periods always exist), then:
      * deliverable_due — one card per submission we still owe, from DELIVERABLE_RUNWAY_DAYS
        before its due date. Sent / under review / accepted / skipped ones are not owed, so
        their cards auto-close; a rejected one is owed again and comes back.
      * contract_ending — one card per threshold (120 / 60 / 30 days before the end date).
    """
    from client.contract_store import get_contract_store

    store = get_contract_store()
    store.roll_forward_org(organization_id, today)

    owed = {"not_started", "in_progress", "rejected"}
    plans: list[dict] = []
    for c in store.list(organization_id, None, True):
        cid, name = c["id"], c.get("title") or "a contract"
        assigned = c.get("assigned_to") or []
        for d in c.get("deliverables") or []:
            for s in d.get("submissions") or []:
                due = _parse_day(s.get("due"))
                if s.get("status") not in owed or due is None:
                    continue
                days = (due - today).days
                if days > DELIVERABLE_RUNWAY_DAYS:
                    continue
                late = days < 0
                recipient = d.get("recipient") or "the government"
                what = f"{d.get('title') or 'deliverable'} ({s.get('period')})"
                plans.append({
                    "dedupe_key": dedupe_key(organization_id, "deliverable_due", None, s["id"]),
                    "organization_id": organization_id,
                    "assigned_to": assigned,
                    "kind": "deliverable_due",
                    "opportunity_id": None,
                    "contact_email": None,
                    "ref_id": cid,
                    "title": (f"Revise and resend the {what} to the {recipient}"
                              if s.get("status") == "rejected"
                              else f"Send the {what} to the {recipient}"),
                    "reason": (f"{'Was due' if late else 'Due'} {due:%b} {due.day} on {name}"
                               + (f" · CDRL {d['cdrl']}" if d.get("cdrl") else "")
                               + (f" — {-days} day{'s' if days != -1 else ''} late." if late else ".")),
                    "due_on": today.isoformat(),
                    "hard_deadline": due.isoformat(),
                    "urgency": "critical" if late else "high" if days <= 2 else "normal",
                    "infeasible": False,
                })
        end = _parse_day((c.get("pop") or {}).get("end"))
        if end is not None:
            left = (end - today).days
            reached = [t for t in CONTRACT_END_THRESHOLDS if 0 <= left <= t]
            if reached:
                t = min(reached)
                plans.append({
                    "dedupe_key": dedupe_key(organization_id, "contract_ending", None, f"{cid}:{t}"),
                    "organization_id": organization_id,
                    "assigned_to": assigned,
                    "kind": "contract_ending",
                    "opportunity_id": None,
                    "contact_email": None,
                    "ref_id": cid,
                    "title": f"{name} ends in {left} day{'s' if left != 1 else ''}",
                    "reason": (f"The period of performance ends {end:%b} {end.day}, {end.year}. "
                               "Check for an option to exercise, and line up the recompete."),
                    "due_on": today.isoformat(),
                    "hard_deadline": end.isoformat(),
                    "urgency": "high" if t <= 30 else "normal",
                    "infeasible": False,
                })
    crm = get_crm_store()
    crm.upsert_actions(plans)
    crm.close_stale_actions(organization_id, CONTRACT_KINDS, [p["dedupe_key"] for p in plans])
    return len(plans)


@celery_app.task(name="action_plan.for_org")
def plan_org_actions(organization_id: str) -> dict:
    """On-demand single-org replan — fired after ingestion, analysis and capture, so the list
    reflects what just happened instead of waiting for tomorrow's beat."""
    return plan_for_org(organization_id)


# How long a pending replan absorbs further requests for the same org.
REPLAN_DEBOUNCE_SECONDS = 120


def request_replan(organization_id: str) -> bool:
    """Ask for a replan, at most once per org per couple of minutes. Returns whether one was
    actually scheduled.

    WHY DEBOUNCED AND NOT A CHORD. The obvious wiring is a chord over the Analyst batch, so
    the replan runs when the last verdict lands. But a chord body only fires if EVERY header
    task succeeded, and analyst tasks legitimately fail (a model timing out, a dead API key) —
    so the one thing guaranteed to skip the replan would be the day the batch went badly. This
    fires from the individual tasks instead, and the Redis key collapses three hundred of them
    into one sweep. It runs whether the batch succeeded, half-failed, or died.

    Best-effort throughout: a replan is a convenience over the daily beat, so a Redis blip must
    never take down the ingestion or capture path that called it.
    """
    try:
        import redis

        from app.settings import settings

        client = redis.Redis.from_url(f"{settings.redis_base_url}/0", decode_responses=True)
        # SET NX EX: the first caller wins the slot, everyone else in the window is a no-op.
        if not client.set(f"replan:{organization_id}", "1", nx=True, ex=REPLAN_DEBOUNCE_SECONDS):
            return False
        plan_org_actions.apply_async(
            args=[organization_id], countdown=REPLAN_DEBOUNCE_SECONDS,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not schedule a replan for org %s: %s", organization_id, exc)
        return False


@celery_app.task(name="action_plan.daily")
def daily_plan() -> dict:
    """Beat entrypoint — replan every org.

    One org failing must not cost the others their day's plan, so each is wrapped.
    """
    db = get_mongodb_client().get_database()
    results = []
    for org in db["organizations"].find({}, {"_id": 1}):
        oid = str(org["_id"])
        try:
            results.append(plan_for_org(oid))
        except Exception as exc:  # noqa: BLE001
            logger.error("action plan failed for org %s: %s", oid, exc, exc_info=True)
    return {"orgs": len(results), "written": sum(r["written"] for r in results)}
