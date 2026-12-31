"""Per-organization workflow settings: contract vehicles, the SAM.gov feed, the weekly scan for
contracts about to end, and the task flow.

Not every customer bids the same way. A DoD capture shop pursues month-long solicitations it
finds on SAM.gov and calls the customer before it writes; a GSA schedule holder answers eBuy
RFQs (never on SAM.gov, so uploaded by hand) inside a week or two, with no call. These
settings let one product serve both. All are admin-edited in Organisation settings, stored
under the org document's `settings`, and DEFAULT TO TODAY'S BEHAVIOUR, so an org that never
touches them sees no change.

The one that defaults OFF is `upcoming_weekly`: the Monday scan for contracts about to end
spends AI credit on every company it covers, so a company gets it only when its admin turns it
on. "Scan now" on the Upcoming page is a person asking, and runs either way.
"""
from __future__ import annotations

from agent.company_profile import _org

TASK_FLOWS = ("capture", "gsa_quote")

# Suggestions shown in the settings field — the org's own list is free text, because vehicles
# come and go and a firm may hold an agency-specific BPA nobody else has heard of.
SUGGESTED_VEHICLES = (
    "GSA MAS", "OASIS+", "Alliant 2", "8(a) STARS III", "VETS 2", "Polaris",
    "CIO-SP4", "NASA SEWP V", "ITES-3S", "GSA BPA",
)


def org_settings(organization_id: str) -> dict:
    """The settings for one org, with defaults filled in."""
    s = ((_org(organization_id) or {}).get("settings") or {})
    feed = s.get("sam_feed") or {}
    weekly = s.get("upcoming_weekly") or {}
    flow = s.get("task_flow")
    return {
        "contract_vehicles": list(s.get("contract_vehicles") or []),
        "sam_feed": {
            "enabled": feed.get("enabled", True),
            "agencies": list(feed.get("agencies") or []),
        },
        # Only a saved True turns the Monday scan on: unset, None or anything else is off.
        "upcoming_weekly": {"enabled": weekly.get("enabled") is True},
        "task_flow": flow if flow in TASK_FLOWS else "capture",
        "download_allowed": list(s.get("download_allowed") or []),
        # Who sees a bid's pricing besides every admin (utils/pricing_view.py).
        "pricing_allowed": list(s.get("pricing_allowed") or []),
    }


def can_download(user: dict) -> bool:
    """Who may take the final files out of Collecct: every admin, plus the emails an admin names."""
    if user.get("role") == "admin":
        return True
    allowed = org_settings(str(user["organization_id"]))["download_allowed"]
    return (user.get("email") or "").lower() in {e.lower() for e in allowed}


def agency_allowed(agency: str | None, agencies: list[str]) -> bool:
    """Does a notice's agency path pass the org's agency filter? An empty filter passes all.

    Matched as a case-insensitive substring of the full path ("GENERAL SERVICES ADMINISTRATION
    › FEDERAL ACQUISITION SERVICE › …"), so "General Services Administration" keeps every GSA
    office and a narrower entry ("Federal Acquisition Service") keeps just that one.
    """
    if not agencies:
        return True
    path = (agency or "").lower()
    return any(a.strip().lower() in path for a in agencies if a.strip())
