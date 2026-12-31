"""Which bid a mail belongs to."""
from utils.bid_mail_match import match, number_key, plain

BIDS = [
    {"id": "b1", "solicitation_number": "FA2518-27-SC-002", "poc_email": "Rosalind.Davis@us.af.mil",
     "recommended_contacts": [{"email": "sam@agency.gov"}]},
    {"id": "b2", "solicitation_number": "W91-QV1-27-R-0042", "poc_email": None, "recommended_contacts": []},
    {"id": "b3", "solicitation_number": "TBD", "poc_email": None, "recommended_contacts": []},
]
SUBS = {
    "b1": [{"id": "s1", "name": "Acme", "contact_email": "dana@acme.com"}],
    "b2": [{"id": "s2", "name": "Acme", "contact_email": "lee@acme.com"},
           {"id": "s3", "name": "Solo Consultant", "contact_email": "solo@gmail.com"}],
}


def _mail(sender="x@nowhere.org", subject="", body="", to=(), conv=None):
    return {"sender_email": sender, "recipients": list(to), "subject": subject, "body": body, "conversation_id": conv}


def _go(msg, threads=None):
    return match(msg, BIDS, SUBS, "nexagen.com", threads)


def test_number_in_the_subject_settles_it_however_it_is_written():
    got = _go(_mail(subject="RE: fa251827sc002 questions"))
    assert got == [{"opportunity_id": "b1", "reason": "number", "sure": True, "subcontractor_id": None}]
    assert _go(_mail(body="<p>Ref W91QV1-27-R-0042</p>"))[0]["opportunity_id"] == "b2"


def test_a_short_or_wordy_number_is_never_matched():
    assert number_key("TBD") == "" and number_key("N/A") == "" and number_key("RFI") == "" and number_key("12345") == ""
    assert _go(_mail(subject="TBD lunch")) == []


def test_unrelated_mail_belongs_to_no_bid():
    assert _go(_mail(sender="news@vendor.com", subject="Our newsletter")) == []


def test_point_of_contact_and_found_contacts_count_any_case():
    assert _go(_mail(sender="rosalind.davis@us.af.mil"))[0] == {
        "opportunity_id": "b1", "reason": "contact", "sure": True, "subcontractor_id": None}
    assert _go(_mail(sender="SAM@agency.gov"))[0]["opportunity_id"] == "b1"


def test_a_company_on_two_bids_goes_on_both_marked_to_check():
    got = _go(_mail(sender="pat@acme.com", subject="Teaming agreement redlines"))
    assert {(g["opportunity_id"], g["reason"], g["sure"], g["subcontractor_id"]) for g in got} == {
        ("b1", "subcontractor", False, "s1"), ("b2", "subcontractor", False, "s2")}


def test_the_number_picks_the_bid_and_still_names_the_subcontractor():
    got = _go(_mail(sender="pat@acme.com", subject="TA for FA2518-27-SC-002"))
    assert got == [{"opportunity_id": "b1", "reason": "number", "sure": True, "subcontractor_id": "s1"}]


def test_a_free_mail_address_matches_only_itself_never_its_host():
    assert _go(_mail(sender="solo@gmail.com"))[0] == {
        "opportunity_id": "b2", "reason": "contact", "sure": True, "subcontractor_id": "s3"}
    assert _go(_mail(sender="someone.else@gmail.com")) == []


def test_mail_we_sent_is_matched_by_who_it_went_to():
    got = _go(_mail(sender="keshav@nexagen.com", to=["dana@acme.com"]))
    assert {g["opportunity_id"] for g in got} == {"b1", "b2"}
    # The exact person is named on b1 only, so b1 is by contact and b2 by company.
    assert {g["opportunity_id"]: g["reason"] for g in got} == {"b1": "contact", "b2": "subcontractor"}


def test_colleagues_alone_match_nothing():
    assert _go(_mail(sender="a@nexagen.com", to=["b@nexagen.com"])) == []


def test_a_reply_in_a_linked_thread_stays_with_its_bid():
    got = _go(_mail(sender="pat@acme.com", conv="c9"), {"c9": ["b2"]})
    assert got == [{"opportunity_id": "b2", "reason": "thread", "sure": True, "subcontractor_id": "s2"}]


def test_html_is_read_as_text():
    assert plain("<style>p{}</style><p>Hello&nbsp;<b>there</b></p>") == "Hello there"


def test_what_one_bid_asks_outlook_to_search_for():
    from tasks.bid_mail_tasks import searches

    got = searches(BIDS[0], SUBS["b1"], "nexagen.com")
    # Its number, the subcontractor's company, and each named person. Never the whole agency.
    assert got[0] == '"FA2518-27-SC-002"'
    assert "participants:acme.com" in got
    assert "participants:rosalind.davis@us.af.mil" in got and "participants:sam@agency.gov" in got
    assert "participants:us.af.mil" not in got and "participants:dana@acme.com" not in got
    # A free-mail contact is searched by the address, never by gmail.com.
    assert searches(BIDS[1], SUBS["b2"], "nexagen.com") == [
        '"W91-QV1-27-R-0042"', "participants:acme.com", "participants:solo@gmail.com"]
    assert searches(BIDS[2], [], "nexagen.com") == []
