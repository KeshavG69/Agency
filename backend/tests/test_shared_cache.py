"""The writers of one bid share a cache: the shared prompt is marked, and one writer goes first."""
import threading
import time

from agno.models.message import Message


def _chat(claude: bool):
    from client.llm_client import _Chat
    chat = _Chat(id="x", api_key="k")
    chat.cache_prefix = claude
    return chat


def test_claude_gets_the_shared_part_as_its_own_cache_point():
    from client.llm_client import CACHE_BREAK
    out = _chat(True)._format_message(Message(role="system", content=f"SOLICITATION{CACHE_BREAK}ROUND RULES"))
    assert out["content"][0] == {"type": "text", "text": "SOLICITATION", "cache_control": {"type": "ephemeral"}}
    assert out["content"][1]["text"].strip() == "ROUND RULES"


def test_other_models_never_see_the_marker():
    from client.llm_client import CACHE_BREAK
    out = _chat(False)._format_message(Message(role="system", content=f"SOLICITATION{CACHE_BREAK}ROUND RULES"))
    assert out["content"] == "SOLICITATION\nROUND RULES"
    plain = _chat(True)._format_message(Message(role="user", content=f"a{CACHE_BREAK}b"))
    assert isinstance(plain["content"], str)  # only the system prompt is split


def test_the_first_writer_goes_ahead_and_the_rest_wait_for_its_first_step():
    from agent.document_writer import _head_start
    lead = _head_start("bid-A")
    assert lead is not None
    assert _head_start("bid-B") is not None          # another bid does not wait on this one
    went = []
    t = threading.Thread(target=lambda: went.append(_head_start("bid-A")))
    t.start(); time.sleep(0.2)
    assert went == []                                 # still waiting
    lead.set(); t.join(2)
    assert went == [None]                             # released, and not a leader
    assert _head_start("bid-A") is None               # later writers pass straight through


def test_a_meter_adds_up_the_calls_made_while_it_is_open():
    from types import SimpleNamespace as M
    from client.llm_client import _count, cost_meter
    with cost_meter() as doc:
        _count(M(cost=0.25, input_tokens=1000, cache_read_tokens=900, output_tokens=50))
        with cost_meter() as helper:      # a helper's calls count for the helper and for the document
            _count(M(cost=0.10, input_tokens=200, cache_read_tokens=0, output_tokens=20))
        _count(M(cost=None, input_tokens=5, cache_read_tokens=0, output_tokens=1))  # a host that reports no charge
    _count(M(cost=9.0, input_tokens=1, cache_read_tokens=0, output_tokens=1))       # after it closed: not counted
    assert doc.usage == {"cost": 0.35, "calls": 3, "input": 1205, "cache_read": 900, "output": 71}
    assert helper.usage["cost"] == 0.10 and helper.usage["calls"] == 1
