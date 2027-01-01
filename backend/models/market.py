"""What the market research agent returns for one bid (agent/market_agent.py)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Holder(BaseModel):
    status: Literal["found", "likely", "none", "unknown"] = Field(
        description="found = an award record is clearly this same work; likely = a record probably is; "
                    "none = this is new work with no earlier contract; unknown = could not tell")
    award: Optional[str] = Field(None, description="The award's `key`, copied exactly from a lookup result")
    why: str = Field("", description="One or two plain sentences: what ties that award to this bid, or why none")


class Competitor(BaseModel):
    name: str = Field(description="The company, as the award record names it")
    awards: list[str] = Field(default_factory=list, description="`key` of each award that shows it does this work")
    why: str = Field("", description="Why it is likely to bid: what it won, from whom")
    strength: str = Field("", description="What it will lean on, in a sentence")
    weakness: str = Field("", description="Where it can be beaten, in a sentence; empty if unknown")
    url: Optional[str] = Field(None, description="A web page that supports this, only when no award record does")


class Point(BaseModel):
    text: str = Field(description="One plain sentence")
    url: Optional[str] = Field(None, description="The web page or award page it comes from, copied exactly")


class MarketIntel(BaseModel):
    summary: str = Field(description="Three or four plain sentences a capture manager reads first")
    holder: Holder
    competitors: list[Competitor] = Field(default_factory=list, description="At most six, the likeliest first")
    comparable: list[str] = Field(default_factory=list, description="`key` of awards that are truly the same kind and "
                                  "size of work as this bid, for the price range; empty if none are")
    customer: list[Point] = Field(default_factory=list, description="What this customer cares about and how it buys "
                                  "this work: at most six, each from the solicitation, an award record or a web page")
    win: list[Point] = Field(default_factory=list, description="How this company wins: at most five themes, each "
                             "tied to something above")
