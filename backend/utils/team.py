"""The bid's subcontractors as the plan's readers see them.

The master plan itself never names a partner (only the company can decide to team). Once a person
has added subcontractors to the bid, this block is put after the plan wherever the plan is read:
the writers, the cross-check, and the mark that says what a document was written from. With no
subcontractor it is the empty string, so a bid without partners reads and hashes exactly as before.

The block is a SHORT LIST: who each subcontractor is, what it does, and whether the company holds
files or a note about it. What those files say is not pasted here: a bid can have a hundred
subcontractors. A writer that needs one looks it up with the two tools at the bottom, and reads
the file itself. A subcontractor with no files has only what SAM.gov and USAspending record.
"""
from __future__ import annotations

import json
from typing import Callable

_INLINE_AWARDS_UP_TO = 12  # subcontractors; past this the awards are looked up, not listed
_FILE_CHARS = 60000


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


def _sam_line(sub: dict) -> str | None:
    sam = sub.get("sam") or {}
    if not sam.get("uei"):
        return None
    bits = [f"registered as {sam.get('legal_business_name')}" if sam.get("legal_business_name") else "",
            f"UEI {sam['uei']}", f"CAGE {sam['cage_code']}" if sam.get("cage_code") else "",
            f"business types: {', '.join(sam['business_types'])}" if sam.get("business_types") else "",
            f"NAICS: {', '.join(sam['naics'][:12])}" if sam.get("naics") else ""]
    return "    * SAM.gov: " + "; ".join(b for b in bits if b) + "."


def _award_lines(sub: dict, cap: int = 5) -> list[str]:
    out = []
    for a in (sub.get("awards") or [])[:cap]:
        what = " ".join((a.get("description") or "").split())[:140]
        bits = [a.get("award_id") or "", a.get("sub_agency") or a.get("agency") or "", _money(a.get("obligated")),
                f"{a.get('start_date') or '?'} to {a.get('end_date') or '?'}"]
        out.append("    * USAspending (prime contract awarded to it): " + ", ".join(b for b in bits if b)
                   + (f": {what}" if what else "") + ".")
    return out


def _readable(docs: list[dict] | None) -> list[dict]:
    return [d for d in docs or [] if d.get("chars")]


def known(sub: dict, docs: list[dict] | None = None, awards: bool = True) -> list[str]:
    """The lines under one subcontractor in the short list. With files or a note: where to read
    them. With neither: the basics the government records, and a line saying that is all."""
    out: list[str] = []
    sam = _sam_line(sub)
    if sam:
        out.append(sam)
    files = _readable(docs)
    note = bool((sub.get("notes") or "").strip())
    if files or note:
        names = ", ".join(f'"{d.get("name")}"' for d in files[:6]) + (f" and {len(files) - 6} more" if len(files) > 6 else "")
        have = " and ".join(x for x in [
            f"{len(files)} file{'s' if len(files) != 1 else ''} from it ({names})" if files else "",
            "a note from your own team" if note else ""] if x)
        out.append(f'    * The company holds {have}. Before you write about its past work, people, certifications '
                   f'or approach, call subcontractor_info("{sub["name"].strip()}") and read what you need.')
        return out
    if awards:
        out += _award_lines(sub)
    elif sub.get("awards"):
        out.append(f'    * USAspending records {len(sub["awards"])} prime contract(s) awarded to it: '
                   f'subcontractor_info("{sub["name"].strip()}") lists them.')
    out.append("    * No files from it and no note: only basic information is known"
               + (" (the lines above)." if len(out) else ". Nothing is recorded about it beyond its name and work."))
    return out


def team_text(subs: list[dict], docs: dict[str, list[dict]] | None = None) -> str:
    """`docs` is {subcontractor id: its uploaded files (name, chars)}."""
    subs = [s for s in subs or [] if (s.get("name") or "").strip()]
    if not subs:
        return ""
    docs = docs or {}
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
        out += known(s, docs.get(s.get("id") or ""), awards=len(subs) <= _INLINE_AWARDS_UP_TO)
    out += ["Name each subcontractor by exactly this name wherever the solicitation asks about teaming, "
            "subcontracting, the organisation or who does which work, and give each only the work listed "
            "for it. About a subcontractor, state only what is listed under it here or what "
            "`subcontractor_info` and `read_subcontractor_file` return for it: what SAM.gov and USAspending "
            "record, what its own files say and what your team noted, used where it strengthens the answer. "
            "A subcontractor's contracts, people and certifications are ITS OWN: never present one as the "
            "company's. Never invent a subcontractor's past performance, staff names, certifications, size "
            "or figures: where the solicitation needs one that is not recorded, leave a fill-in for the company."]
    return "\n".join(out)


def bid_team_text(organization_id: str, opportunity_id: str) -> str:
    from client.subcontractor_store import get_subcontractor_store

    store = get_subcontractor_store()
    subs = store.list(organization_id, opportunity_id)
    return team_text(subs, store.docs_by_sub(organization_id, opportunity_id) if subs else None)


def _same(a: str, b: str) -> bool:
    return " ".join((a or "").lower().split()) == " ".join((b or "").lower().split())


def subcontractor_tools(organization_id: str, opportunity_id: str,
                        on_call: Callable[[str, str, int | None], None] | None = None) -> list[Callable]:
    """`subcontractor_info` and `read_subcontractor_file` for one bid, bound to it: the model names
    a subcontractor, never a bid or a company. No subcontractor on the bid gives no tools."""
    from client.subcontractor_store import get_subcontractor_store

    store = get_subcontractor_store()
    if not opportunity_id or not store.list(organization_id, opportunity_id):
        return []

    def told(kind: str, what: str, n: int | None) -> None:
        if on_call:
            try:
                on_call(kind, what, n)
            except Exception:  # noqa: BLE001 — reporting is a courtesy
                pass

    def find(name: str) -> tuple[dict | None, str]:
        subs = [s for s in store.list(organization_id, opportunity_id) if (s.get("name") or "").strip()]
        hit = [s for s in subs if _same(s["name"], name)]
        if not hit:
            needle = " ".join((name or "").lower().split())
            hit = [s for s in subs if needle and needle in s["name"].lower()]
        if len(hit) == 1:
            return hit[0], ""
        return None, ("No one subcontractor on this bid matches that name. They are: "
                      + "; ".join(s["name"].strip() for s in subs[:200]))

    def subcontractor_info(name: str) -> str:
        """Everything recorded about ONE subcontractor on this bid. `name` as the SUBCONTRACTORS
        list gives it. Returns its work and roles, the note your own team wrote about it, its
        SAM.gov registration, the prime contracts USAspending records for it, facts already
        checked against its own files (each with the quote and the file), and the list of its
        files with their sizes. Read a file with read_subcontractor_file. With no files and no
        note, the SAM.gov and USAspending records are all that is known: say no more than that."""
        sub, why = find(name)
        if not sub:
            return why
        docs = store.list_docs(organization_id, opportunity_id, sub["id"])
        files = _readable(docs)
        told("subcontractor", sub["name"].strip(), len(files))
        sam = sub.get("sam") or {}
        facts = [{k: f.get(k) for k in ("kind", "text", "file", "quote")}
                 for f in ((sub.get("profile") or {}).get("facts") or []) if f.get("verified")]
        return json.dumps({
            "name": sub["name"].strip(), "work": sub.get("work") or "", "brings": _roles(sub),
            "note_from_your_own_team": (sub.get("notes") or "").strip() or None,
            "sam_gov": {k: sam.get(k) for k in ("legal_business_name", "uei", "cage_code", "business_types", "naics")
                        if sam.get(k)} or None,
            "usaspending_prime_contracts": [
                {k: a.get(k) for k in ("award_id", "agency", "sub_agency", "obligated", "start_date", "end_date",
                                       "description") if a.get(k) not in (None, "")}
                for a in (sub.get("awards") or [])[:8]],
            "facts_checked_against_its_files": facts,
            "files": [{"file": d.get("name"), "characters": d.get("chars")} for d in files],
            "files_that_could_not_be_read": [{"file": d.get("name"), "why": d.get("read_note")}
                                             for d in docs if not d.get("chars") and d.get("read_note")],
            "what_is_known": ("its files, your team's note and the government records above"
                              if files or (sub.get("notes") or "").strip()
                              else "only the government records above: no files and no note are held"),
        }, default=str)

    def read_subcontractor_file(name: str, file: str, start: int = 0) -> str:
        """The text of one of a subcontractor's own files (its capability statement, past
        performance, resumes), about 60,000 characters from `start`. `name` and `file` as
        subcontractor_info gives them. What it says is true of THAT company, not of ours."""
        sub, why = find(name)
        if not sub:
            return why
        docs = _readable(store.list_docs(organization_id, opportunity_id, sub["id"], with_text=True))
        doc = next((d for d in docs if _same(d.get("name") or "", file)), None)
        if not doc:
            return ("No such file for this subcontractor. Its files: "
                    + ("; ".join(d.get("name") or "" for d in docs) or "none"))
        told("subcontractor_file", f"{doc.get('name')} ({sub['name'].strip()})", None)
        text = doc.get("text") or ""
        start = max(0, int(start or 0))
        part = text[start:start + _FILE_CHARS]
        more = start + _FILE_CHARS < len(text)
        return part + (f"\n…[more: call again with start={start + _FILE_CHARS}]" if more else "")

    return [subcontractor_info, read_subcontractor_file]
