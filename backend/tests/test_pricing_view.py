"""Who sees a bid's pricing."""
import asyncio

from utils import pricing_view
from utils.pricing_view import guarded, hide_in_row, is_price_line

ROW = {"status": "ready", "items": [
    {"id": "a", "title": "Technical volume", "production": "write", "files": [{"id": "d1", "title": "Tech.docx"}]},
    {"id": "b", "title": "Price volume", "production": "price",
     "files": [{"id": "d2", "title": "PriceIQ pricing.xlsx", "edit_url": "https://x"}],
     "pricing": {"status": "priced", "total": 1200000, "periods": [{"label": "Base", "total": 600000}],
                 "positions": 14, "estimated_staffing": 3, "review_url": "https://priceiq/p/1",
                 "proposal_id": "p1", "priced_at": "2026-12-31", "subcontractors": ["Acme"]}},
    {"id": "c", "title": "Uploaded rates", "kind": "pricing", "production": "upload",
     "files": [{"id": "d3", "title": "rates.xlsx"}]},
]}


def test_price_lines_are_told_apart():
    assert [is_price_line(i) for i in ROW["items"]] == [False, True, True]


def test_someone_without_access_gets_the_total_and_nothing_under_it():
    out = hide_in_row(ROW)
    tech, price, rates = out["items"]
    assert tech == ROW["items"][0]
    assert price["files"] == [] and rates["files"] == [] and price["pricing_hidden"] is True
    assert price["pricing"] == {"status": "priced", "total": 1200000, "priced_at": "2026-12-31"}
    # The stored row is not touched.
    assert ROW["items"][1]["pricing"]["review_url"] and ROW["items"][1]["files"]


def test_other_answers_pass_through():
    assert hide_in_row({"status": "reading"}) == {"status": "reading"}
    assert hide_in_row(None) is None and hide_in_row("x") == "x"


def test_guard_hides_for_a_member_and_not_for_an_admin(monkeypatch):
    monkeypatch.setattr(pricing_view, "can_see_pricing", lambda u: u["role"] == "admin")

    @guarded
    def plain(opportunity_id: str, current_user: dict) -> dict:
        return ROW

    @guarded
    async def waited(opportunity_id: str, current_user: dict) -> dict:
        return ROW

    assert plain(opportunity_id="o", current_user={"role": "admin"}) is ROW
    assert plain(opportunity_id="o", current_user={"role": "user"})["items"][1]["files"] == []
    assert asyncio.run(waited(opportunity_id="o", current_user={"role": "user"}))["items"][1]["files"] == []
    assert plain.__name__ == "plain"


def test_admins_always_see_pricing_and_named_people_do(monkeypatch):
    from utils import org_settings as settings_mod

    monkeypatch.setattr(settings_mod, "org_settings", lambda org: {"pricing_allowed": ["Kate@Nexagen.com"]})
    see = pricing_view.can_see_pricing
    assert see({"role": "admin", "organization_id": "o", "email": "x@y.com"})
    assert see({"role": "user", "organization_id": "o", "email": "kate@nexagen.com"})
    assert not see({"role": "user", "organization_id": "o", "email": "sam@nexagen.com"})
