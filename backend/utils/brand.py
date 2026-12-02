"""A company's look on its proposal documents: its name as it writes it, and its logo.

For now one house style, Nexagen's (the user, 2026-12-03: "use the template of the Nexagen
document"; a per-company template library comes later). The layout copies Nexagen's current
volumes (PRiMES 2, Sept 2026): Times New Roman, navy #284C82 headings, logo on the cover, a
light-blue and navy band along the cover's foot. The logo is Nexagen's own and goes only on a
Nexagen document; any other company gets the same layout without a logo.
"""
from __future__ import annotations

import re
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets" / "brand"
COVER_BAND = ASSETS / "cover_band.png"

_LOGOS = {re.compile(r"\bnexagen\b", re.I): ASSETS / "nexagen_logo.png"}

# Words SAM.gov's all-caps legal names should keep in a set form when written for people.
_FIXED = {"INC": "Inc", "INC.": "Inc.", "LLC": "LLC", "LLP": "LLP", "LP": "LP", "PLLC": "PLLC",
          "CORP": "Corp", "CORP.": "Corp.", "CO": "Co", "CO.": "Co.", "LTD": "Ltd", "LTD.": "Ltd.",
          "USA": "USA", "US": "US", "IT": "IT", "AI": "AI", "OF": "of", "AND": "and", "THE": "the"}


def display_name(name: str | None) -> str:
    """'NEXAGEN NETWORKS, INC.' -> 'Nexagen Networks, Inc.' (how the company writes itself). A name
    that isn't all capitals is the company's own spelling and is kept."""
    name = (name or "").strip()
    if not name or name != name.upper() or not re.search(r"[A-Z]", name):
        return name
    words = []
    for i, w in enumerate(name.split()):
        bare = w.rstrip(",")
        tail = w[len(bare):]
        fixed = _FIXED.get(bare)
        if fixed and (i or fixed[0].isupper()):
            words.append(fixed + tail)
        elif len(bare) <= 3 and not re.search(r"[AEIOU]", bare):
            words.append(w)  # an acronym: "BTS", "SRC"
        else:
            words.append(bare.capitalize() + tail)
    return " ".join(words)


def short_name(name: str | None) -> str:
    """'Nexagen Networks, Inc.' -> 'Nexagen': how an RFI answer is signed ("Nexagen Response:")."""
    full = display_name(name)
    words = [w for w in re.split(r"[\s,]+", full) if w and w.lower() not in ("the", "a", "an")]
    return words[0] if words else full


def logo_for(name: str | None) -> Path | None:
    for pattern, path in _LOGOS.items():
        if name and pattern.search(name) and path.exists():
            return path
    return None


def looks_internal(name: str | None) -> bool:
    """An org's internal handle ("parth-parikh-org"), which must never be printed as the company."""
    n = (name or "").strip()
    return not n or bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", n)) or n.lower().endswith("-org")
