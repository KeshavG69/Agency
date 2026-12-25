"""A pursuit: can we bid, who to talk to, and the steps counted back from the contract's end."""
from datetime import date

from agent import pursuit as p

TODAY = date(2026, 12, 26)
VEHICLES = {
    "IDV_OURS": {"piid": "W15P7T19D0085", "solicitation": "W15P7T15R0008", "end_date": "2027-05-14"},
    "IDV_THEIRS": {"piid": "W15P7T19D0089", "solicitation": "W15P7T15R0008", "end_date": "2027-05-14",
                   "name": "THIS CONTRACT WILL PROVIDE ACC-APG CUSTOMERS AND OTHERS WITH A LONG PARAGRAPH"},
    "IDV_OTHER": {"piid": "FA930426D5001", "solicitation": "FA930425R5000", "end_date": "2030-12-09"},
    "IDV_BLANK": {"piid": "X1", "solicitation": None},
}
PAST = [{"award_id": "W15P7T22F0172", "vehicle_key": "IDV_OURS", "office": "W6QK ACC-APG",
         "naics": "541715", "psc": "R425", "obligated": 61_000_000},
        {"award_id": "N1", "office": "NSWC DAHLGREN", "naics": "541512", "psc": "DA01", "obligated": 5_000_000}]
HELD = p.held_vehicles(PAST, VEHICLES)


def _row(vehicle_key=None, **kw):
    return {"vehicle": VEHICLES[vehicle_key]["piid"] if vehicle_key else None, "vehicle_key": vehicle_key,
            "vehicle_multiple": True if vehicle_key else None, **kw}


def _fact(facts, label):
    return next(f for f in facts if f["label"] == label)


def test_the_same_vehicle_is_matched_by_its_solicitation_not_its_contract_number():
    # Every holder of a multiple-award vehicle has its own contract number.
    assert HELD == {"W15P7T15R0008": "W15P7T19D0085"}
    theirs = p.vehicle_info(_row("IDV_THEIRS"), VEHICLES, HELD)
    assert theirs["held"] is True and theirs["held_via"] == "W15P7T19D0085"
    assert p.vehicle_info(_row("IDV_OTHER"), VEHICLES, HELD)["held"] is False
    assert p.vehicle_info(_row("IDV_BLANK"), VEHICLES, HELD)["held"] is None   # the record is silent
    assert p.vehicle_info(_row(), VEHICLES, HELD) is None                      # not under a vehicle


def test_the_vehicle_fact_states_the_record_and_never_guesses():
    company = {"business_types": ["Women-Owned Small Business"], "largest_contract": 61_000_000}

    def facts(key, **kw):
        row = _row(key, end_date="2027-01-12", **kw)
        row["vehicle_info"] = p.vehicle_info(row, VEHICLES, HELD)
        return p.bid_facts(row, company)

    held = facts("IDV_THEIRS")
    assert _fact(held, "Vehicle")["tone"] == "ok" and "W15P7T19D0085" in _fact(held, "Vehicle")["text"]
    assert "LONG PARAGRAPH" not in _fact(held, "Vehicle")["text"]        # a scope paragraph is not a name
    assert _fact(held, "Where the re-bid appears")["tone"] == "check"
    assert _fact(held, "Vehicle end")["tone"] == "ok"                    # May 2027 is after Jan 2027
    assert _fact(facts("IDV_OTHER"), "Vehicle")["tone"] == "warn"
    assert _fact(facts("IDV_BLANK"), "Vehicle")["tone"] == "check"
    assert _fact(facts(None), "Vehicle")["tone"] == "ok"                 # stand-alone: SAM.gov
    late = _row("IDV_THEIRS", end_date="2027-10-28")                     # the order outlives its vehicle
    late["vehicle_info"] = p.vehicle_info(late, VEHICLES, HELD)
    assert _fact(p.bid_facts(late, company), "Vehicle end")["tone"] == "warn"


def test_set_aside_size_and_competition_facts():
    company = {"business_types": ["Women-Owned Small Business"], "largest_contract": 10_000_000}
    f = p.bid_facts({"set_aside": "8A COMPETED", "obligated": 30_000_000, "size_fit": "stretch",
                     "competition": "NOT COMPETED"}, company)
    aside = _fact(f, "Set-aside")
    assert aside["tone"] == "check" and "Women-Owned Small Business" in aside["evidence"]
    assert _fact(f, "Size")["tone"] == "check" and "$30M" in _fact(f, "Size")["text"]
    assert _fact(f, "Last competition")["tone"] == "warn"
    open_ = p.bid_facts({"set_aside": "NO SET ASIDE USED.", "competition": "FULL AND OPEN COMPETITION",
                         "offers": 1}, company)
    assert _fact(open_, "Set-aside")["tone"] == "ok"
    assert _fact(open_, "Last competition")["tone"] == "check"           # one offer: no real competition


def test_steps_are_dated_back_from_the_end_and_only_one_is_next():
    pursuit = {"contract": {"end_date": "2028-09-29", "office": "ACC-APG"}, "steps": {}}
    steps = p.plan(pursuit, TODAY)
    assert [s["id"] for s in steps] == list(p.STEP_ORDER)
    assert [s["due_on"] for s in steps] == ["2026-12-26", "2027-04-08", "2027-09-30", "2028-01-03", "2028-02-02"]
    assert [s["id"] for s in steps if s["next"]] == ["qualify"]
    assert not any(s["behind"] for s in steps)
    done = {**pursuit, "steps": {"qualify": {"done_at": "2026-12-26"}}}
    assert p.next_step(done, TODAY)["id"] == "meet_office"
    assert p.next_step({**pursuit, "steps": {s: {"done_at": "x"} for s in p.STEP_ORDER}}, TODAY) is None


def test_a_contract_found_late_puts_finding_the_rebid_first_and_everything_on_today():
    pursuit = {"contract": {"end_date": "2027-01-12"}, "steps": {}}
    steps = p.plan(pursuit, TODAY)
    assert steps[0]["id"] == "find_rfp" and steps[0]["next"] and steps[0]["behind"]
    assert steps[0]["title"] == "Check whether the re-bid is already out" and "17 days" in steps[0]["why"]
    assert {s["due_on"] for s in steps} == {"2026-12-26"}
    assert not next(s for s in steps if s["id"] == "qualify")["behind"]   # it has no date of its own
    ended = p.plan({"contract": {"end_date": "2026-12-01"}, "steps": {}}, TODAY)
    assert "has ended" in ended[0]["why"]


def test_the_wording_follows_the_role_and_the_vehicle():
    sub = p.plan({"contract": {"end_date": "2028-09-29"}, "role": "sub", "steps": {}}, TODAY)
    assert next(s for s in sub if s["id"] == "team")["title"] == "Find a prime to team with"
    multi = p.plan({"contract": {"end_date": "2028-09-29", "vehicle_info": {"multiple": True}}, "steps": {}}, TODAY)
    assert next(s for s in multi if s["id"] == "find_rfp")["title"] == "Ask when the next order request goes out"


NOTICES = [
    {"_id": 1, "title": "Network support RFI", "opp_type": "Sources Sought", "naics": "541715", "psc_code": "D399",
     "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG", "posted_date": "2026-12-10",
     "response_deadline": "2027-01-20", "poc_name": "RACHEL L. MORESI", "poc_email": "Rachel.Moresi@army.mil"},
    {"_id": 2, "title": "Mowing", "opp_type": "Solicitation", "naics": "561730", "psc_code": "S208",
     "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG (00080)", "posted_date": "2026-12-12",
     "poc_name": "Rachel L. Moresi", "poc_email": "rachel.moresi@army.mil"},
    {"_id": 3, "title": "Closed one", "opp_type": "Solicitation", "naics": "541715",
     "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG", "response_deadline": "2026-11-01",
     "poc_email": "noreply@army.mil"},
    {"_id": 4, "title": "Another office", "opp_type": "Presolicitation", "naics": "541715",
     "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG NATICK", "poc_email": "x@army.mil"},
    {"_id": 5, "title": "An award", "opp_type": "Award Notice", "naics": "541715",
     "agency": "DEPT OF DEFENSE › DEPT OF THE ARMY › W6QK ACC-APG"},
]


def test_office_people_are_one_row_per_address_from_that_office_only():
    people = p.office_people("W6QK ACC-APG", NOTICES)
    assert [(x["name"], x["email"], x["notices"]) for x in people] == [
        ("Rachel L. Moresi", "rachel.moresi@army.mil", 2)]
    assert people[0]["latest_notice"] == "Mowing" and people[0]["known_by"] == []
    assert p.office_people(None, NOTICES) == []


def test_a_notice_is_offered_only_for_the_same_office_and_kind_of_work():
    contract = {"office": "W6QK ACC-APG", "naics": "541715", "psc": "R425"}
    got = p.matching_notices(contract, NOTICES, TODAY, set())
    assert [n["id"] for n in got] == ["1"] and got[0]["early"] and got[0]["match"] == "NAICS"
    assert p.matching_notices(contract, NOTICES, TODAY, {"1"}) == []        # the person said "not it"


def test_closest_past_contracts_prefer_the_same_office():
    got = p.closest_past({"office": "W6QK ACC-APG", "naics": "541512", "psc": "DA01"}, PAST)
    assert [a["award_id"] for a in got] == ["W15P7T22F0172", "N1"] and got[0]["same_office"]
    assert p.closest_past({"office": "ELSEWHERE", "naics": "999999"}, PAST) == []


def test_capitals_become_readable_and_acronyms_survive():
    assert p.pretty("PROGRAM MANAGEMENT OPERATIONS (PMO) SUPPORT") == "Program management operations (PMO) support"
    assert p.pretty("SETA SERVICES FOR PEO IEW&S") == "SETA services for PEO IEW&S"
    assert p.pretty("Already Mixed Case") == "Already Mixed Case"
    assert p.pretty(None) is None
    assert p.company_name("CACI TECHNOLOGIES, LLC") == "CACI Technologies, LLC"
    assert p.company_name("OBXTEK INC") == "Obxtek Inc"
    assert p.company_key("Enterprise Resource Performance, LLC") == "enterprise resource"
    assert p.company_key("OBXTEK INC") == "obxtek"


# ---- has the re-bid already happened? ------------------------------------------------------
CONTRACT = {"key": "OLD", "office": "W6QK ACC-APG", "recipient_uei": "HOLDER1", "obligated": 40_000_000,
            "description": "GLOBAL AGILE INTEGRATED TRANSPORT (GAIT) NETWORK SUPPORT CENTER",
            "end_date": "2027-07-02"}


def test_titles_are_compared_on_their_distinctive_words():
    assert p.title_overlap("GLOBAL AGILE INTEGRATED TRANSPORT (GAIT) NETWORK SUPPORT CENTER",
                           "Global Agile Integrated Transport Network Operations") >= p.SIMILAR
    assert p.title_overlap("SETA SERVICES FOR PEO IEW&S", "Mowing services") == 0      # too few words to judge
    assert p.title_overlap("Network support center", "Carpet installation and painting") == 0
    assert p.title_overlap(None, "anything at all here") == 0


def test_notices_are_sorted_look_alikes_first_and_marked_when_in_the_pipeline():
    found = [
        {"id": "n1", "title": "Carpet installation", "type": "Solicitation", "active": True, "posted_date": "2026-12-01"},
        {"id": "n2", "title": "Global Agile Integrated Transport network follow-on", "type": "Sources Sought",
         "active": True, "posted_date": "2026-11-01"},
        {"id": "n3", "title": "GAIT Agile Integrated Transport Global award", "type": "Award Notice",
         "active": False, "posted_date": "2026-10-01", "awardee": "ACME INC"},
        {"id": "n2", "title": "duplicate", "type": "Sources Sought"},
        {"id": "n4", "title": "A sale", "type": "Sale of Surplus Property"},
    ]
    got = p.sort_notices(CONTRACT, found, {"n2": "opp-9"})
    assert [(n["id"], n["kind"], n["similar"]) for n in got] == [
        ("n3", "award", True), ("n2", "early", True), ("n1", "rebid", False)]
    assert got[1]["opportunity_id"] == "opp-9" and got[0]["opportunity_id"] is None


def test_new_contracts_are_kept_only_from_the_same_office_and_when_they_could_be_the_replacement():
    awards = [
        {"key": "OLD", "office": "W6QK ACC-APG", "recipient_uei": "HOLDER1", "obligated": 1},          # itself
        {"key": "a1", "award_id": "A1", "office": "W6QK ACC-APG", "recipient_uei": "HOLDER1",
         "obligated": 1_400_000, "description": "ENGINEERING FOR PRODUCTION"},                        # small, other subject
        {"key": "a2", "award_id": "A2", "office": "W6QK ACC-APG", "recipient_uei": "HOLDER1",
         "obligated": 30_000_000, "description": "NETWORK OPERATIONS"},                               # similar size
        {"key": "a3", "award_id": "A3", "office": "W6QK ACC-APG", "recipient_uei": "OTHER",
         "obligated": 500_000, "description": "GLOBAL AGILE INTEGRATED TRANSPORT NETWORK"},           # similar name
        {"key": "a4", "award_id": "A4", "office": "W6QK ACC-APG", "recipient_uei": "OTHER",
         "obligated": 500_000, "description": "LAWN CARE"},                                            # noise
        {"key": "a5", "award_id": "A5", "office": "ELSEWHERE", "recipient_uei": "HOLDER1",
         "obligated": 50_000_000, "description": "GLOBAL AGILE INTEGRATED TRANSPORT NETWORK"},        # other office
    ]
    got = p.sort_awards(CONTRACT, awards)
    assert [(a["award_id"], a["likely"]) for a in got["incumbent"]] == [("A2", True), ("A1", False)]
    assert [(a["award_id"], a["similar"]) for a in got["others"]] == [("A3", True)]


def _checked(**check):
    return {"contract": CONTRACT, "notices_dismissed": [],
            "check": {"status": "done", "notices": [], "awards": {"incumbent": [], "others": []}, **check}}


def test_the_summary_never_calls_a_small_unrelated_contract_the_follow_on():
    small = {"id": "a1", "award_id": "A1", "obligated": 1_400_000, "similar": False, "likely": False}
    big = {"id": "a2", "award_id": "A2", "obligated": 30_000_000, "start_date": "2026-07-01",
           "similar": False, "likely": True}
    said = p.check_sentence(_checked(awards={"incumbent": [small], "others": []}), TODAY)
    assert "probably not the follow-on" in said and "may be the follow-on" not in said
    assert p.finding_ids(_checked(awards={"incumbent": [small], "others": []})) == []
    said = p.check_sentence(_checked(awards={"incumbent": [big, small], "others": []}), TODAY)
    assert "A2" in said and "may be the follow-on" in said
    assert p.finding_ids(_checked(awards={"incumbent": [big, small], "others": []})) == ["a2"]


def test_the_summary_says_nothing_found_not_that_nothing_is_out():
    assert p.check_sentence(_checked(), TODAY) == "Nothing that looks like the re-bid on SAM.gov or USAspending."
    vehicle = _checked()
    vehicle["contract"] = {**CONTRACT, "vehicle_info": {"multiple": True}}
    assert "ask the office" in p.check_sentence(vehicle, TODAY)
    noisy = _checked(notices=[{"id": "n1", "kind": "rebid", "active": True, "similar": False}])
    assert "1 open solicitation from this office" in p.check_sentence(noisy, TODAY)
    assert p.finding_ids(noisy) == []                       # listed on the page, not put on Today


def test_a_look_alike_notice_is_a_finding_until_the_person_rules_it_out():
    hit = _checked(notices=[{"id": "n9", "kind": "rebid", "active": True, "similar": True}])
    assert p.finding_ids(hit) == ["n9"] and "may be the re-bid" in p.check_sentence(hit, TODAY)
    hit["notices_dismissed"] = ["n9"]
    assert p.finding_ids(hit) == [] and p.open_findings(hit)["notices"] == []
    won = _checked(notices=[{"id": "n3", "kind": "award", "active": False, "similar": True, "awardee": "ACME INC"}],
                   extended={"from": "2027-07-02", "to": "2028-01-02"})
    said = p.check_sentence(won, TODAY)
    assert "extended: it now ends Jan 2, 2028" in said and "won by ACME Inc" in said   # a four-letter name is kept as written, like CACI


def test_the_step_tells_what_the_check_found():
    pursuit = _checked(notices=[{"id": "n9", "kind": "rebid", "active": True, "similar": True}])
    step = next(s for s in p.plan(pursuit, TODAY) if s["id"] == "find_rfp")
    assert "may be the re-bid" in step["why"]
