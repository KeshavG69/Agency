"""Market intelligence: nothing about a contract is shown on the agent's word."""
from agent import market_agent as ma
from models.market import Competitor, Holder, MarketIntel, Point


def _award(key, who, paid, end="2027-03-01"):
    return {"key": key, "award_id": key.upper(), "recipient": who, "obligated": paid, "start_date": "2023-03-02",
            "end_date": end, "sub_agency": "Federal Highway Administration", "url": f"https://usaspending.gov/award/{key}",
            "description": "LTPP TECHNICAL SUPPORT"}


SEEN = {"a1": _award("a1", "WSP USA INC", 3_000_000.0), "a2": _award("a2", "STANTEC CONSULTING", 5_000_000.0),
        "a3": _award("a3", "WSP USA INC", 1_000_000.0), "own": _award("own", "NEXAGEN NETWORKS, INC.", 9.0)}


def _intel(**over):
    base = dict(summary="s", holder=Holder(status="found", award="a1", why="same programme"), competitors=[],
                comparable=[], customer=[], win=[])
    return MarketIntel(**{**base, **over})


def settle(intel, pages=frozenset()):
    return ma.settle(intel, dict(SEEN), set(pages), "Nexagen Networks, Inc.", {"sub_agency": "FHWA", "note": None})


def test_the_holder_is_read_from_the_record_not_from_the_agent():
    out = settle(_intel())
    assert out["holder"]["award"]["recipient"] == "WSP USA Inc" and out["holder"]["award"]["obligated"] == 3_000_000.0
    assert out["holder"]["ours"] is False


def test_a_holder_with_no_record_is_not_a_holder():
    out = settle(_intel(holder=Holder(status="found", award="made-up", why="I recall it is Acme")))
    assert out["holder"]["status"] == "unknown" and out["holder"]["award"] is None and "Acme" not in out["holder"]["why"]
    assert settle(_intel(holder=Holder(status="none", why="a new study")))["holder"]["status"] == "none"


def test_competitors_keep_only_real_awards_and_never_include_the_company_itself():
    out = settle(_intel(competitors=[
        Competitor(name="wsp", awards=["a1", "ghost", "a3"], why="runs it"),
        Competitor(name="Nexagen Networks Inc", awards=["own"]),
        Competitor(name="Hearsay LLC", url="https://not-opened.example"),
        Competitor(name="Lab Co", url="https://opened.example/page")]), pages={"https://opened.example/page"})
    names = [c["name"] for c in out["competitors"]]
    assert names == ["WSP USA Inc", "Hearsay LLC", "Lab Co"]
    wsp, hearsay, lab = out["competitors"]
    assert [a["key"] for a in wsp["awards"]] == ["a1", "a3"] and wsp["verified"] and wsp["holder"]
    assert not hearsay["verified"] and hearsay["url"] is None
    assert lab["verified"] and lab["url"] == "https://opened.example/page"


def test_a_point_citing_a_page_nobody_opened_is_marked():
    out = settle(_intel(customer=[Point(text="From the solicitation."), Point(text="From a page.", url="https://x.example/a"),
                                  Point(text="Invented.", url="https://never.example")]), pages={"https://x.example/a"})
    assert [(p["verified"], p["url"]) for p in out["customer"]] == [(True, None), (True, "https://x.example/a"), (False, None)]


def test_a_price_range_needs_three_contracts():
    assert ma.price_range([SEEN["a1"], SEEN["a2"]]) is None
    assert ma.price_range([SEEN["a1"], SEEN["a2"], SEEN["a3"]]) == {"count": 3, "low": 1e6, "median": 3e6, "high": 5e6}
    out = settle(_intel(comparable=["a1", "a2", "a3", "ghost"]))
    assert out["price"]["count"] == 3 and len(out["comparable"]) == 3


def test_the_planner_gets_nothing_until_it_is_ready_and_unconfirmed_points_say_so():
    assert ma.for_planner(None) == "" and ma.for_planner({"status": "building", "summary": "x"}) == ""
    row = {**settle(_intel(competitors=[Competitor(name="Hearsay LLC")], win=[Point(text="Stress data quality.")])),
           "status": "ready"}
    text = ma.for_planner(row)
    assert "NEVER name another company" in text and "(UNCONFIRMED): Hearsay LLC" in text and "Stress data quality." in text


def test_agency_names_are_taken_only_when_the_words_match(monkeypatch):
    from utils import usaspending as u

    u.subtier_name.cache_clear()
    monkeypatch.setattr(u, "_call", lambda *a, **k: {"results": [
        {"subtier_agency": {"name": "Coast Guard Auxiliary"}}, {"subtier_agency": {"name": "U.S. Coast Guard"}}]})
    assert u.subtier_name("HOMELAND SECURITY, DEPARTMENT OF › US COAST GUARD › ALC (00038)") == "U.S. Coast Guard"
    u.subtier_name.cache_clear()
    monkeypatch.setattr(u, "_call", lambda *a, **k: {"results": [{"subtier_agency": {"name": "Something Else"}}]})
    assert u.subtier_name("X, DEPARTMENT OF › US COAST GUARD") is None
    u.subtier_name.cache_clear()


def test_record_keys_never_show_in_a_sentence():
    seen_key = "CONT_AWD_693JK322C00001_6957_-NONE-_-NONE-"
    SEEN[seen_key] = {**_award("x", "SOUTHWEST RESEARCH INSTITUTE", 1.0), "key": seen_key, "award_id": "693JK322C00001"}
    try:
        out = settle(_intel(win=[Point(text=f"Subcontract to the holder of {seen_key}, not prime."),
                                 Point(text="See CONT_AWD_UNKNOWN_1234_-NONE-_-NONE-.")]))
    finally:
        del SEEN[seen_key]
    assert out["win"][0]["text"] == "Subcontract to the holder of 693JK322C00001 (Southwest Research Institute), not prime."
    assert out["win"][1]["text"] == "See a contract on record."
