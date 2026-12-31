"""The bid's subcontractors as the plan's readers see them.

The master plan itself never names a partner (only the company can decide to team). Once a person
has added subcontractors to the bid, this block is put after the plan wherever the plan is read:
the writers, the cross-check, and the mark that says what a document was written from. With no
subcontractor it is the empty string, so a bid without partners reads and hashes exactly as before.
"""
from __future__ import annotations


def _roles(sub: dict) -> str:
    out = []
    for r in sub.get("roles") or []:
        title = (r.get("title") or "").strip()
        if not title:
            continue
        n = r.get("people") or 1
        out.append(f"{n} {title}" if n > 1 else title)
    return ", ".join(out)


def _money(v) -> str:  # noqa: ANN001
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return ""


def known(sub: dict) -> list[str]:
    """What is known about a subcontractor beyond what a person typed, each line naming where it
    comes from: SAM.gov, the government's award records, or the company's own uploaded file."""
    out: list[str] = []
    sam = sub.get("sam") or {}
    if sam.get("uei"):
        bits = [f"registered as {sam.get('legal_business_name')}" if sam.get("legal_business_name") else "",
                f"UEI {sam['uei']}", f"CAGE {sam['cage_code']}" if sam.get("cage_code") else "",
                f"business types: {', '.join(sam['business_types'])}" if sam.get("business_types") else "",
                f"NAICS: {', '.join(sam['naics'][:12])}" if sam.get("naics") else ""]
        out.append("    * SAM.gov: " + "; ".join(b for b in bits if b) + ".")
    for a in (sub.get("awards") or [])[:5]:
        what = " ".join((a.get("description") or "").split())[:140]
        bits = [a.get("award_id") or "", a.get("sub_agency") or a.get("agency") or "", _money(a.get("obligated")),
                f"{a.get('start_date') or '?'} to {a.get('end_date') or '?'}"]
        out.append("    * USAspending (prime contract awarded to it): " + ", ".join(b for b in bits if b)
                   + (f": {what}" if what else "") + ".")
    for f in ((sub.get("profile") or {}).get("facts") or [])[:25]:
        if f.get("verified") and (f.get("text") or "").strip():
            out.append(f"    * Its own file \"{f.get('file')}\" ({f.get('kind')}): {f['text'].strip()} "
                       f"[\"{' '.join((f.get('quote') or '').split())}\"]")
    return out


def team_text(subs: list[dict]) -> str:
    subs = [s for s in subs or [] if (s.get("name") or "").strip()]
    if not subs:
        return ""
    out = ["", "", "SUBCONTRACTORS ON THIS BID (entered by the company; not proven by the company's library. This "
                   "overrides any line above that says to name or imply no partner: the organisation is the "
                   "PEOPLE above plus these companies):"]
    for s in subs:
        line = f"- {s['name'].strip()}"
        if (s.get("work") or "").strip():
            line += f": {s['work'].strip()}"
        roles = _roles(s)
        if roles:
            line += f" Brings: {roles}."
        out.append(line)
        out += known(s)
    out += ["Name each subcontractor by exactly this name wherever the solicitation asks about teaming, "
            "subcontracting, the organisation or who does which work, and give each only the work listed "
            "for it. About a subcontractor, state only what is listed under it here: what SAM.gov and "
            "USAspending record, and what its own files say, used where it strengthens the answer. Never "
            "invent a subcontractor's past performance, staff names, certifications, size or figures: where "
            "the solicitation needs one that is not listed, leave a fill-in for the company."]
    return "\n".join(out)


def bid_team_text(organization_id: str, opportunity_id: str) -> str:
    from client.subcontractor_store import get_subcontractor_store

    return team_text(get_subcontractor_store().list(organization_id, opportunity_id))
