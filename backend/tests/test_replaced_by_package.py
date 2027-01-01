"""A checklist line the package wrote as separate sections is set aside (never deleted) and
leaves the counts. Anything a person touched, added, or that is not Collecct's to write stays."""
from client.requirements_store import counted, replaced_by_package


def _line(**over):
    return {"title": "White Paper", "production": "write", "files": [], "gen_status": None,
            "done": False, "note": "", "added_by_person": False, **over}


def test_an_untouched_line_collecct_was_to_write_is_replaced():
    assert replaced_by_package(_line())


def test_pricing_forms_and_company_documents_stay():
    for kind in ("price", "sign", "provide"):
        assert not replaced_by_package(_line(production=kind))


def test_anything_a_person_touched_or_added_stays():
    assert not replaced_by_package(_line(added_by_person=True))
    assert not replaced_by_package(_line(done=True))
    assert not replaced_by_package(_line(note="use the 2024 version"))
    assert not replaced_by_package(_line(files=[{"name": "wp.docx"}]))
    assert not replaced_by_package(_line(gen_status="written"))


def test_the_packages_own_lines_are_never_replaced():
    assert not replaced_by_package(_line(added_by_package=True))


def test_replaced_lines_leave_the_counts():
    rows = [_line(), {**_line(title="Old"), "replaced_by_package": True}]
    assert [i["title"] for i in counted(rows)] == ["White Paper"]


def test_a_line_is_set_aside_only_when_a_written_document_covers_it():
    from client.requirements_store import covered

    line = {"title": "Part IV - Past Performance"}
    price = {"title": "Volume II - Price Proposal", "production": "price", "detail": "Part IV - Past Performance: five contracts"}
    assert not covered(line, [price])  # nobody writes a price item
    assert covered(line, [{**price, "production": "write"}])
    assert covered({"title": "White Paper"}, [{"title": "Executive Summary", "phase": "Phase I - White Paper"}])


def test_writing_is_never_folded_into_a_price_item():
    from agent.phase_plan import BidPhases, Phase, PhaseItem, fold_parts

    bid = BidPhases.model_construct(phases=[Phase(name="One", order=1, due_now=True, items=[
        PhaseItem(title="Volume II", kind="volume", production="price"),
        PhaseItem(title="Past Performance", kind="volume", part_of="Volume II")])])
    assert fold_parts(bid) == 0 and len(bid.phases[0].items) == 2


def test_a_priced_line_never_becomes_a_written_one(monkeypatch):
    """Its price files would then be shown to people who may not see pricing."""
    import utils.requirement_match as rm
    from test_bid_package import _FakeReqStore

    old = {"id": "p1", "title": "Volume II", "kind": "volume", "production": "price", "pricing": {"status": "priced"},
           "files": [{"id": "f", "title": "PriceIQ pricing.xlsx"}]}
    monkeypatch.setattr(rm, "pair", lambda new, olds: {0: olds[0]})
    row = _FakeReqStore([old]).sync("org", "opp", [{"title": "Volume II", "kind": "volume", "production": "write", "detail": ""}])
    written, priced = row["items"]
    assert written["production"] == "write" and not written["files"]
    assert priced["id"] == "p1" and priced["production"] == "price" and priced["files"]
