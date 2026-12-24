"""What code guarantees around the company voice. Fake library and model: no network.

    uv run pytest tests/test_voice_profile.py -q
"""
import pytest

import agent.voice_profile as vp

_P1 = ("Team Nexagen offers an all-encompassing approach to ensure we maximize the competency of our "
       "personnel. Scope: As prime contractor, Nexagen provides program management, application "
       "development and sustainment across sixteen enclaves for the Navy customer and its fleet sites.")
_P2 = ("Our CAS Operation Team offers round-the-clock Tier I-III IT support at the network operations "
       "center, and Nexagen supports more than 1,500 servers and workstations for the Navy customer, "
       "with help desk triage, escalation and network monitoring around the clock.")
_P3 = ("Comtech has been an integral part of MCSC operations for twenty years. We supported deployment "
       "of redundant networks in operating centers overseas, network operations help desk support for "
       "Tier I-III users and assisted with the migration effort across the enterprise.")
NEXAGEN_A = "\n\n".join([_P1, _P2, _P3] * 2)
NEXAGEN_B = ("We conduct thorough vetting during our recruitment process to ensure candidates have the skills "
             "to excel within our team. Unlike static reporting tools, our dashboard is interactive and gives "
             "help desk managers real-time visibility into ticket volume and escalation paths.") * 6
OUR_DRAFT = "NEXAGEN will staff the desk. [NEEDS: staffing ratio] [CHECK: hours] [NEEDS: metrics] " * 40


class FakeStore:
    def __init__(self, rows, texts):
        self.rows, self.texts = rows, texts

    def analysed(self, org, categories=None, **k):
        return [r for r in self.rows if not categories or r["category"] in categories]

    def source_text(self, org, item_id):
        return self.texts[item_id]

    def source_texts(self, org, ids):
        return {i: self.source_text(org, i) for i in ids}


@pytest.fixture
def library(monkeypatch):
    rows = [{"item_id": "a", "name": "WESS Technical.docx", "category": "past_proposal", "version": "1"},
            {"item_id": "b", "name": "Recruiting Approach.docx", "category": "technical_approach", "version": "1"},
            {"item_id": "ours", "name": "Volume I Technical Approach.docx", "category": "past_proposal", "version": "3"},
            {"item_id": "draft", "name": "Saved elsewhere.docx", "category": "past_proposal", "version": "1"},
            {"item_id": "rfp", "name": "RFQ.pdf", "category": "solicitation", "version": "1"}]
    texts = {"a": NEXAGEN_A, "b": NEXAGEN_B, "ours": OUR_DRAFT, "draft": OUR_DRAFT, "rfp": "x" * 2000}
    store = FakeStore(rows, texts)
    import client.library_store as ls
    import agent.company_profile as cp

    monkeypatch.setattr(ls, "get_library_store", lambda: store)
    monkeypatch.setattr(vp, "_generated_ids", lambda: {"ours"})  # a file Collecct wrote
    monkeypatch.setattr(cp, "company_context", lambda org: ("NEXAGEN NETWORKS, INC.", ""))
    saved = {}
    monkeypatch.setattr(vp, "_save", lambda org, doc: saved.update(doc))
    return saved


def fake_profile(monkeypatch, traits):
    seen = {}

    def run(build, message, model, **k):
        seen["message"] = message
        return vp.VoiceProfile(summary="Nexagen writes plainly.", traits=traits)

    monkeypatch.setattr(vp, "run_structured", run)
    return seen


def test_learns_only_from_what_the_company_wrote(library, monkeypatch):
    seen = fake_profile(monkeypatch, [vp.Trait(trait="Say Team Nexagen", examples=["Team Nexagen offers an all-encompassing approach"])])
    vp.build_voice_profile("org")
    assert "WESS Technical.docx" in seen["message"] and "Recruiting Approach.docx" in seen["message"]
    assert "Volume I Technical Approach.docx" not in seen["message"]  # Collecct's own draft
    assert "Saved elsewhere.docx" not in seen["message"]  # full of our [NEEDS]/[CHECK] markers
    assert "RFQ.pdf" not in seen["message"]  # a solicitation it received, not its writing
    assert [s["item_id"] for s in library["samples"]] == ["a", "b"]


def test_examples_must_be_in_the_files_and_empty_traits_are_dropped(library, monkeypatch):
    fake_profile(monkeypatch, [
        vp.Trait(trait="Contrast with 'Unlike'", examples=["Unlike static reporting tools, our dashboard is interactive",
                                                          "Unlike every other vendor we are the best in the world"]),
        vp.Trait(trait="Invented habit", examples=["Nexagen always closes with a haiku about the mission"]),
    ])
    out = vp.build_voice_profile("org")
    traits = out["profile"]["traits"]
    assert [t["trait"] for t in traits] == ["Contrast with 'Unlike'"]
    assert traits[0]["examples"] == ["Unlike static reporting tools, our dashboard is interactive"]


def test_too_few_documents_means_no_voice(library, monkeypatch):
    import client.library_store as ls

    monkeypatch.setattr(ls, "get_library_store", lambda: FakeStore(
        [{"item_id": "a", "name": "One.docx", "category": "past_proposal"}], {"a": NEXAGEN_A}))
    fake_profile(monkeypatch, [])
    cleared = []
    monkeypatch.setattr(vp, "_clear", lambda org: cleared.append(org))
    assert vp.build_voice_profile("org") is None and not library
    assert cleared == ["org"]  # an old profile doesn't linger once its documents are gone


def test_example_paragraphs_skip_partners_and_our_markers(library):
    voice = {"samples": [{"item_id": "a"}, {"item_id": "b"}, {"item_id": "draft"}]}
    got = vp.example_paragraphs("org", "Tier I-III IT support network operations help desk", voice, n=5)
    assert got and all("Comtech" not in p for p in got)  # a teaming partner's voice
    assert all("[NEEDS:" not in p for p in got)


def test_notes_win_and_facts_rule_is_stated(monkeypatch):
    monkeypatch.setattr(vp, "current_voice", lambda org, rebuild=True: {
        "voice": {"profile": {"summary": "Plain.", "traits": [{"trait": "Use numbers", "examples": ["6,285 tickets"]}]},
                  "samples": [{"item_id": "a"}]},
        "notes": "Never say leverage."})
    monkeypatch.setattr(vp, "example_paragraphs", lambda *a, **k: [])
    block, n = vp.writer_block("org", "help desk")
    assert n == 1 and "Never say leverage." in block and "win over anything above" in block
    assert "only figures proven from the library" in block


def test_no_voice_means_no_block(monkeypatch):
    monkeypatch.setattr(vp, "current_voice", lambda org, rebuild=True: {"voice": None, "notes": ""})
    assert vp.writer_block("org", "help desk") == ("", 0)


def test_voice_never_breaks_a_write(monkeypatch):
    import tasks.proposal_tasks as pt

    def boom(*a, **k):
        raise RuntimeError("mongo down")

    monkeypatch.setattr(vp, "writer_block", boom)
    assert pt._voice_for("org", {"title": "Volume I"}) == ("", 0)


def test_rfi_answers_are_never_signed_with_the_org_handle():
    from agent.proposal_writer import _response_name

    assert _response_name("NEXAGEN NETWORKS, INC.") == "Nexagen"
    assert _response_name("parth-parikh-org", 'Refer to the company as "Nexagen" or "Team Nexagen"') == "Nexagen"
    assert _response_name("parth-parikh-org", "") == "[NEEDS: company name]"
