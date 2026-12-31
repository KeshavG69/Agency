"""Which bid a mail belongs to, from clues a person could check by eye. No model is asked.

Strongest first:
  number        the bid's solicitation number is written in the subject or body
  thread        the mail is in an Outlook conversation already linked to the bid
  contact       someone on the mail is a named person on the bid: its point of contact, a contact
                found for it, or a subcontractor's contact
  subcontractor someone on the mail is at a subcontractor's company (same mail domain)

A number or a thread settles it. People and companies can sit on several bids: one bid found is
taken as sure, more than one puts the mail on each of them marked "check this", for a person to
keep or remove.
"""
from __future__ import annotations

import html
import re

# Mail hosts anyone can have an address at: sharing one says nothing about a company.
FREE_MAIL = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com",
    "yahoo.co.uk", "yahoo.co.in", "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com",
    "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net", "mail.com", "zoho.com", "rediffmail.com",
}
_TAG = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")


def domain(email: str | None) -> str:
    return (email or "").rpartition("@")[2].strip().lower()


def plain(body: str | None, is_html: bool | None = None) -> str:
    text = body or ""
    if is_html or (is_html is None and "<" in text and ">" in text):
        text = html.unescape(_TAG.sub(" ", text))
    return re.sub(r"\s+", " ", text).strip()


def number_key(number: str | None) -> str:
    """A solicitation number as it is compared: letters and digits only. Too short, or with no
    digit in it, is no number to match on ("TBD", "N/A", "RFI")."""
    key = _NOT_ALNUM.sub("", (number or "").upper())
    return key if len(key) >= 6 and any(c.isdigit() for c in key) else ""


def _people(msg: dict) -> set[str]:
    out = {(msg.get("sender_email") or "").strip().lower()}
    out |= {(r or "").strip().lower() for r in msg.get("recipients") or []}
    return {p for p in out if "@" in p}


def bid_people(bid: dict, subs: list[dict]) -> dict[str, str | None]:
    """Each named person's address on the bid -> the subcontractor they belong to, if any."""
    out: dict[str, str | None] = {}
    for email in [bid.get("poc_email"), *[(c or {}).get("email") for c in bid.get("recommended_contacts") or []]]:
        if email and "@" in email:
            out[email.strip().lower()] = None
    for s in subs:
        email = (s.get("contact_email") or "").strip().lower()
        if "@" in email:
            out[email] = s.get("id")
    return out


def match(msg: dict, bids: list[dict], subs_by_bid: dict[str, list[dict]], own_domain: str = "",
          threads: dict[str, list[str]] | None = None) -> list[dict]:
    """[{opportunity_id, reason, sure, subcontractor_id}] for one mail; empty when it belongs to
    no bid. `msg` has sender_email, recipients, subject, body, conversation_id. `threads` maps a
    conversation id to the bids it is already linked to."""
    text = _NOT_ALNUM.sub("", f"{msg.get('subject') or ''} {plain(msg.get('body'), msg.get('body_is_html'))}".upper())
    own = (own_domain or "").lower()
    others = {p for p in _people(msg) if not (own and own not in FREE_MAIL and domain(p) == own)}
    other_domains = {domain(p) for p in others} - FREE_MAIL

    sure: dict[str, dict] = {}
    maybe: dict[str, dict] = {}
    for bid in bids:
        bid_id = bid["id"]
        subs = subs_by_bid.get(bid_id) or []
        people = bid_people(bid, subs)
        by_domain = {domain(s.get("contact_email")): s.get("id") for s in subs
                     if domain(s.get("contact_email")) and domain(s.get("contact_email")) not in FREE_MAIL
                     and domain(s.get("contact_email")) != own}
        who = next((people[p] for p in others if p in people and people[p]), None) \
            or next((by_domain[d] for d in other_domains if d in by_domain), None)
        key = number_key(bid.get("solicitation_number"))
        if key and key in text:
            sure[bid_id] = {"opportunity_id": bid_id, "reason": "number", "sure": True, "subcontractor_id": who}
        elif bid_id in ((threads or {}).get(msg.get("conversation_id") or "") or []):
            sure[bid_id] = {"opportunity_id": bid_id, "reason": "thread", "sure": True, "subcontractor_id": who}
        elif others & people.keys():
            maybe[bid_id] = {"opportunity_id": bid_id, "reason": "contact", "subcontractor_id": who}
        elif other_domains & by_domain.keys():
            maybe[bid_id] = {"opportunity_id": bid_id, "reason": "subcontractor", "subcontractor_id": who}
    if sure:
        return list(sure.values())
    return [{**m, "sure": len(maybe) == 1} for m in maybe.values()]
