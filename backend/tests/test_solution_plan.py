"""The Solution tab: a person's changes to the plan, and the plan settled on its own."""
from agent.master_plan import (Area, Innovation, MasterPlan, Person, Product, Reference, Sourced, Target,
                               apply_edits, plan_text)


def _src(text="Holds CMMI Level 3", verified=True):
    return Sourced(text=text, file_id="f1", quote="appraised at CMMI Level 3", verified=verified)


def _plan() -> MasterPlan:
    return MasterPlan(
        offer="A staffed service desk for the base.",
        themes=["Fewer outages", "Faster fixes"],
        areas=[Area(name="Service desk", approach="Run it 24/7."), Area(name="Network", approach="Monitor it.")],
        products=[Product(name="OrionHub", does="Deploys software", fits=True, requirement="deploy", role="pipeline",
                          source=_src())],
        innovations=[Innovation(name="Auto triage", problem="slow tickets", how="Sorts tickets.", different="No queue.",
                                measure="30% faster", maturity="fielded", source=_src())],
        targets=[Target(outcome="Resolution time", target="30% lower", basis="proposed")],
        schedule=["Day 1: start"],
        people=[Person(role="Program Manager", name="A. Person", source=_src()), Person(role="Network Lead")],
        references=[Reference(name="Contract A", why_relevant="Same size", facts=[_src()]),
                    Reference(name="Contract B", why_relevant="Same customer", facts=[_src()])],
        company_facts=[_src("UEI ABC123")],
    )


def test_untouched_parts_stay():
    p = apply_edits(_plan(), {"offer": "A new offer."})
    assert p.offer == "A new offer."
    assert p.themes == ["Fewer outages", "Faster fixes"] and len(p.areas) == 2 and len(p.references) == 2


def test_an_empty_offer_keeps_the_old_one():
    assert apply_edits(_plan(), {"offer": "   "}).offer == "A staffed service desk for the base."


def test_lines_are_replaced_and_blank_ones_dropped():
    p = apply_edits(_plan(), {"themes": ["One", "  ", "Two"], "risks": ["Slow hiring: start early"]})
    assert p.themes == ["One", "Two"] and p.risks == ["Slow hiring: start early"]


def test_rows_keep_their_proof_and_cannot_claim_any():
    sent = [{"_i": 0, "name": "Smart triage", "maturity": "fielded",
             "source": {"text": "x", "file_id": "evil", "quote": "made up", "verified": True}},
            {"name": "A brand new idea", "maturity": "fielded", "how": "Somehow.",
             "source": {"text": "x", "file_id": "evil", "quote": "made up", "verified": True}}]
    p = apply_edits(_plan(), {"innovations": sent})
    kept, added = p.innovations
    # Reworded, so the library's proof no longer covers it: not "fielded", and no source.
    assert kept.name == "Smart triage" and kept.source is None and kept.maturity == "proposed"
    # An added row is the person's idea: never "fielded", never sourced, whatever was sent.
    assert added.name == "A brand new idea" and added.maturity == "new" and added.source is None


def test_removing_and_reordering_rows():
    p = apply_edits(_plan(), {"areas": [{"_i": 1}, {"name": "Training", "approach": "Teach users."}]})
    assert [a.name for a in p.areas] == ["Network", "Training"]


def test_a_row_sent_twice_or_out_of_range_is_ignored():
    p = apply_edits(_plan(), {"areas": [{"_i": 0}, {"_i": 0}, {"_i": 9}, {"_i": True}, "junk"]})
    assert [a.name for a in p.areas] == ["Service desk"]


def test_a_changed_name_loses_the_proof_for_the_old_one():
    p = apply_edits(_plan(), {"people": [{"_i": 0, "name": "B. Other"}, {"_i": 1, "name": "C. New"}]})
    assert p.people[0].name == "B. Other" and p.people[0].source is None
    assert p.people[1].name == "C. New" and p.people[1].source is None
    same = apply_edits(_plan(), {"people": [{"_i": 0, "name": "A. Person", "role": "PM"}, {"_i": 1}]})
    assert same.people[0].source is not None and same.people[0].role == "PM"
    assert same.people[1].name is None


def test_proven_rows_can_be_left_out_but_not_added_or_reworded():
    sent = [{"_i": 1, "name": "Renamed", "facts": []}, {"name": "Invented contract", "why_relevant": "x"}]
    p = apply_edits(_plan(), {"references": sent, "company_facts": []})
    assert [r.name for r in p.references] == ["Contract B"] and len(p.references[0].facts) == 1
    assert p.company_facts == []


def test_a_product_can_be_taken_out_of_the_offer_only():
    p = apply_edits(_plan(), {"products": [{"_i": 0, "fits": False}]})
    assert p.products[0].fits is False and p.products[0].why_not
    assert apply_edits(p, {"products": [{"_i": 0, "fits": True}]}).products[0].fits is False


def test_the_writers_read_the_changed_plan():
    before = plan_text(_plan())
    after = plan_text(apply_edits(_plan(), {"offer": "A different offer entirely."}))
    assert "A different offer entirely." in after and after != before


def test_junk_never_raises():
    for junk in ({"areas": "x"}, {"people": [1, None]}, {"themes": {"a": 1}}, {"products": ["x"]}, {"targets": None}):
        apply_edits(_plan(), junk)


def test_an_untouched_row_keeps_its_proof_and_maturity():
    row = _plan().innovations[0].model_dump()
    p = apply_edits(_plan(), {"innovations": [{"_i": 0, **{k: row[k] for k in ("name", "problem", "how", "different", "measure")}}]})
    assert p.innovations[0].maturity == "fielded" and p.innovations[0].source.verified


def test_a_changed_target_is_ours_not_the_solicitations():
    plan = _plan()
    plan.targets[0].basis = "solicitation"
    same = apply_edits(plan, {"targets": [{"_i": 0, "outcome": "Resolution time", "target": "30% lower"}]})
    assert same.targets[0].basis == "solicitation"
    changed = apply_edits(plan, {"targets": [{"_i": 0, "outcome": "Resolution time", "target": "50% lower"}]})
    assert changed.targets[0].basis == "proposed" and changed.targets[0].target == "50% lower"


def test_sending_everything_back_unchanged_changes_nothing():
    """A save must not alter wording the person did not touch: any change to the plan's text
    makes the next build rewrite, and bill for, every document."""
    plan = _plan()
    plan.offer = "An offer with a trailing space. "
    plan.themes = ["  padded theme  ", "x" * 3000]
    plan.areas[0].approach = "Ends with a newline.\n"
    plan.people[1].name = None
    plan.schedule = [f"Step {n}" for n in range(80)]
    sent = plan.model_dump()
    for key in ("areas", "innovations", "targets", "people", "products", "references", "methods", "company_facts", "savings"):
        sent[key] = [{**row, "_i": i} for i, row in enumerate(sent[key])]
    after = apply_edits(plan, sent)
    assert plan_text(after) == plan_text(plan) and after.model_dump() == plan.model_dump()
    # The browser sends an unnamed person as "", not null.
    sent["people"][1]["name"] = ""
    assert apply_edits(plan, sent).model_dump() == plan.model_dump()
