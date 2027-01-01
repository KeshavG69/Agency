"""The fixes from the end-to-end run of 2027-01-01: parts of one file are not written twice, a
dead build is noticed by its silence, the Analyst's score matches its decision, a blank is not
an answer, and a gap a subcontractor covers is marked without touching the score."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent.phase_plan import BidPhases, Phase, PhaseItem, fold_parts


def _bid(items: list[PhaseItem]) -> BidPhases:
    return BidPhases(summary="one round", phases=[Phase(name="Quote", order=1, due_now=True, items=items)])


def test_a_tab_of_the_quote_is_folded_into_the_quote():
    bid = _bid([
        PhaseItem(title="Technical Quote", kind="volume", detail="Tabs: work plan, schedule."),
        PhaseItem(title="Quality Assurance Plan", kind="plan", detail="PRS lines and AQLs.", part_of="Technical Quote"),
        PhaseItem(title="Schedule", kind="plan", part_of="technical quote"),
        PhaseItem(title="Price Quote", kind="pricing", production="price", part_of="Technical Quote"),
        PhaseItem(title="Staffing Plan", kind="plan"),
    ])
    assert fold_parts(bid) == 2
    titles = [i.title for i in bid.phases[0].items]
    assert titles == ["Technical Quote", "Price Quote", "Staffing Plan"]  # a price never goes inside
    detail = bid.phases[0].items[0].detail
    assert "Quality Assurance Plan (PRS lines and AQLs.)" in detail
    assert detail.count("Schedule") == 1 or "Also inside this file: Schedule" not in detail  # already named: not repeated


def test_a_part_whose_file_is_not_listed_is_still_written():
    bid = _bid([PhaseItem(title="Schedule", kind="plan", part_of="Volume I")])
    assert fold_parts(bid) == 0
    assert [i.title for i in bid.phases[0].items] == ["Schedule"]


def test_a_build_that_stops_stamping_is_dead_in_minutes():
    from routers.package import _STUCK, _dead

    now = datetime.now(timezone.utc)
    alive = {"status": "building", "stage_at": now - timedelta(minutes=40), "beat_at": now - timedelta(seconds=30)}
    silent = {"status": "building", "stage_at": now - timedelta(minutes=8), "beat_at": now - timedelta(minutes=6)}
    queued = {"status": "building", "stage_at": now - timedelta(minutes=30), "beat_at": None}
    old = {"status": "building", "stage_at": now - timedelta(minutes=80), "beat_at": None}
    assert not _dead(alive, "", _STUCK)   # slow, but the worker is there
    assert _dead(silent, "", _STUCK)      # the worker died six minutes ago
    assert not _dead(queued, "", _STUCK)  # not picked up yet: the long limit applies
    assert _dead(old, "", _STUCK)
    assert not _dead({"status": "ready", "beat_at": now - timedelta(hours=3)}, "", _STUCK)
    assert _dead({"plan_status": "building", "plan_beat_at": now - timedelta(minutes=6)}, "plan_", _STUCK)


def test_the_score_is_held_inside_its_decisions_band():
    from agent.analyst_agent import agree
    from models.verdict import AnalystVerdict

    def verdict(decision: str, score: int) -> AnalystVerdict:
        return AnalystVerdict.model_construct(bid_decision=decision, priority_score=score)

    assert agree(verdict("Bid", 45)).priority_score == 55
    assert agree(verdict("Bid", 82)).priority_score == 82
    assert agree(verdict("Watch", 70)).priority_score == 54
    assert agree(verdict("Watch", 20)).priority_score == 35
    assert agree(verdict("No-Bid", 60)).priority_score == 34


def test_a_blank_is_not_an_answer():
    from agent.proposal_grader import _BLANK

    assert _BLANK.search("Name | [Insert Project Manager / Supervisor name]")
    assert _BLANK.search("Signed: ____________")
    assert not _BLANK.search("We report irregularities within 24 hours [Table 9].")


def test_only_real_subcontractors_and_real_gaps_are_marked(monkeypatch):
    import agent.capability_agent as cap

    matrix = {"areas": [{"name": "Engineering", "requirements": [
        {"id": "g1", "text": "HF propagation analysis", "score": 1},
        {"id": "g2", "text": "USAGM station knowledge", "score": 2},
        {"id": "s1", "text": "Monthly reporting", "score": 4}]}]}
    answer = cap._Covers(covered=[
        cap._Cover(id="g1", partner="meridian  shortwave", why="Its statement lists propagation analysis."),
        cap._Cover(id="g2", partner="Someone Else Inc", why="Made up."),
        cap._Cover(id="s1", partner="Meridian Shortwave", why="Not a gap."),
        cap._Cover(id="zz", partner="Meridian Shortwave", why="No such row.")])
    monkeypatch.setattr(cap, "run_structured", lambda *a, **k: answer)
    cover = cap.partner_cover(matrix, "Meridian Shortwave: propagation analysis", ["Meridian Shortwave"])
    assert cover == {"g1": {"partner": "Meridian Shortwave", "why": "Its statement lists propagation analysis."}}
    assert cap.partner_cover(matrix, "", ["Meridian Shortwave"]) == {}  # nothing known: nothing asked

    matrix["areas"][0]["requirements"][0]["partner"] = "Meridian Shortwave"
    brief = cap.matrix_brief({**matrix, "status": "ready"})
    assert "covered by the subcontractor Meridian Shortwave" in brief


def test_a_subcontractor_is_recognised_by_the_name_its_own_files_use():
    from agent.capability_agent import _which

    names = ["Meridian Shortwave Engineering (TEST)", "Continental Electronics Corporation"]
    assert _which("Meridian Shortwave Engineering LLC", ["Meridian Shortwave Engineering"]) == "Meridian Shortwave Engineering"
    assert _which("Meridian Shortwave Engineering", names) == names[0]
    assert _which("continental electronics corporation", names) == names[1]
    assert _which("Electronics", ["Continental Electronics", "Apex Electronics"]) is None  # two could be meant
    assert _which("Someone Else Inc", names) is None


def test_the_heartbeat_stamps_until_the_run_is_no_longer_the_one_building(monkeypatch):
    import time

    import tasks.package_tasks as pt

    class Store:
        beats, alive = 0, True

        def start_beat(self, org, opp, plan=False):
            return "run1"

        def beat(self, org, opp, run, plan=False):
            assert run == "run1"
            self.beats += 1
            return self.alive

    store = Store()
    monkeypatch.setattr(pt, "get_package_store", lambda: store)
    monkeypatch.setattr(pt, "_BEAT_SECONDS", 0.01)
    pt.keep_alive("org", "opp123456")
    time.sleep(0.15)
    assert store.beats >= 3          # it keeps stamping while the build runs
    store.alive = False              # the build finished, failed or was replaced
    time.sleep(0.1)
    seen = store.beats
    time.sleep(0.1)
    assert store.beats == seen       # and then it stops by itself


def test_a_part_handed_in_as_its_own_file_is_not_missing_from_the_volume():
    from agent.proposal_grader import _own_file

    assert _own_file("Signed SF 33 (Blocks 12-18)", "Signed SF 33 and completed Section B")
    assert _own_file("Completed Section B", "Signed SF 33 and completed Section B.docx")
    assert _own_file("Section K representations and certifications", "Section K Representations and Certifications")
    assert _own_file("Amendment acknowledgments (SF 30)", "Solicitation Amendment Acknowledgments (SF 30).pdf")
    assert not _own_file("Signed SF 33", "Solicitation Amendment Acknowledgments (SF 30)")
    assert not _own_file("OCI statement", "Volume III - Technical Proposal")
    assert not _own_file("Security compliance statement", "Section K Representations and Certifications")


def test_the_graders_known_slips_are_corrected_by_code(monkeypatch, tmp_path):
    """A replay of what the reviewer model really answered on 2027-01-01, since its answer changes
    from run to run: a blank listed as a flag, three parts marked missing although each was handed
    in as its own form, and documents named by a short name."""
    import agent.proposal_grader as pg

    v2 = "Volume II - Solicitation Offer and Award OCI Administrative Information.docx"
    v4 = "Volume IV - Past Performance.docx"
    text = {v2: "OCI statement: Nexagen has no known conflict of interest. Nexagen acknowledges receipt of each amendment.",
            v4: "CPARS: [Insert CPARS ratings for this contract, if assessed]. INOC ratings are Exceptional to Very Good."}
    for name in text:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(pg, "read_file", lambda p: {"name": Path(p).name, "kind": "docx", "text": text[Path(p).name],
                                                    "pages": 5, "size": 1, "margins": None, "page_size": None})
    said = pg.Judgement(
        elements=[pg.Element(document="Volume II", name="Signed SF 33 (Blocks 12-18)", present=False),
                  pg.Element(document="Volume II", name="Completed Section K representations", present=False),
                  pg.Element(document="Volume II", name="Acknowledgment of all amendments (SF 30)", present=False),
                  pg.Element(document="Volume II", name="Cognizant Government office", present=False),
                  pg.Element(document="Volume II", name="OCI statement", present=True,
                             quote="Nexagen has no known conflict of interest")],
        flags=[pg.Flag(kind="unsupported_claim", document="Volume IV",
                       quote="[Insert CPARS ratings for this contract, if assessed]",
                       why="No flag: this is an explicit blank, not a factual claim."),
               pg.Flag(kind="attested_as_fact", document="Volume II",
                       quote="Nexagen acknowledges receipt of each amendment",
                       why="An attestation only the company can make.")])
    monkeypatch.setattr(pg, "_judge", lambda *a, **k: said)
    items = [{"title": "Volume II - Solicitation, Offer and Award"}, {"title": "Volume IV - Past Performance"}]
    beside = [("Signed SF 33 and completed Section B.docx", "Signed SF 33 and completed Section B"),
              ("Section K Representations and Certifications.docx", "Section K Representations and Certifications"),
              ("Solicitation Amendment Acknowledgments (SF 30).pdf", "Solicitation Amendment Acknowledgments (SF 30)")]
    g = pg.grade_phase([tmp_path / v2, tmp_path / v4], items, {"name": "Round"}, {}, beside=beside)

    flags = g["judgement"]["flags"]
    assert [f["kind"] for f in flags] == ["attested_as_fact"]          # the blank is not a flag
    assert flags[0]["document"] == v2                                    # "Volume II" is the real file's name
    assert g["summary"]["unsupported_claims"] == 0
    missing = g["summary"]["compliance"]["missing_parts"]
    assert missing == [f"{v2}: Cognizant Government office"]             # only what is really absent
    own = [e["name"] for e in g["judgement"]["elements"] if "its own file" in e["quote"]]
    assert len(own) == 3


def test_a_short_document_name_finds_one_file_or_none():
    from agent.proposal_grader import _document

    names = ["Volume I - Proposal Index.docx", "Volume II - Offer and Award.docx", "Volume III - Technical Proposal.docx"]
    assert _document("Volume I", names) == names[0]       # not II or III, which also start with "Volume I"
    assert _document("Volume II", names) == names[1]
    assert _document("Volume III - Technical Proposal.docx", names) == names[2]
    assert _document("Volume", names) == "Volume"         # three could be meant: left alone
    assert _document("Cover Letter", names) == "Cover Letter"
