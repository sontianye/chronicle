"""Tests for the layered renderer + Anthropic / OpenAI adapters."""

from chronicle import ChunkType
from chronicle.adapters.anthropic import to_anthropic_messages
from chronicle.adapters.openai import to_openai_messages
from chronicle.render import LAYER_NAMES, render_layers
from tests.conftest import make_store


def _seed(s):
    s.append(type=ChunkType.SYSTEM_DIRECTIVE, payload={"text": "be helpful"})
    s.append(type=ChunkType.CONSTRAINT, payload={"text": "no JWT", "severity": "hard"})
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "What's Tokyo weather?"})
    call = s.append(
        type=ChunkType.TOOL_CALL,
        payload={"name": "weather", "arguments": {"city": "Tokyo"}},
    )
    s.append(
        type=ChunkType.TOOL_RESULT,
        parent_id=call.id,
        payload={"result": "23C, sunny"},
    )
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "Tokyo is 23C."})
    return call


def test_render_layers_have_canonical_order():
    s = make_store()
    _seed(s)
    layers = render_layers(s)
    assert [L.name for L in layers] == list(LAYER_NAMES)


def test_render_buckets_chunks_correctly():
    s = make_store()
    _seed(s)
    layers = {L.name: L for L in render_layers(s)}
    assert any(c.type is ChunkType.SYSTEM_DIRECTIVE for c in layers["system_directive"].chunks)
    assert any(c.type is ChunkType.CONSTRAINT for c in layers["constraint"].chunks)
    # All conversational chunks fall into active_tail when there are few turns.
    convo = layers["history"].chunks + layers["active_tail"].chunks
    assert any(c.type is ChunkType.USER_MESSAGE for c in convo)


def test_cache_keys_change_when_layer_mutates():
    s = make_store()
    _seed(s)
    keys_before = {L.name: L.cache_key for L in render_layers(s)}
    s.append(type=ChunkType.CONSTRAINT, payload={"text": "no PHP", "severity": "soft"})
    keys_after = {L.name: L.cache_key for L in render_layers(s)}
    assert keys_before["system_directive"] == keys_after["system_directive"]
    assert keys_before["constraint"] != keys_after["constraint"]


def test_anthropic_adapter_produces_valid_shape():
    s = make_store()
    _seed(s)
    req = to_anthropic_messages(s)
    payload = req.as_dict()
    assert "messages" in payload
    assert any(m["role"] == "user" for m in payload["messages"])
    # Expect a tool_use block referencing the call id.
    found_tool_use = False
    for m in payload["messages"]:
        for blk in m["content"]:
            if blk.get("type") == "tool_use":
                assert blk["name"] == "weather"
                found_tool_use = True
    assert found_tool_use


def test_anthropic_tool_result_pairs_with_tool_use():
    s = make_store()
    call = _seed(s)
    req = to_anthropic_messages(s)
    tool_use_id = None
    for m in req.messages:
        for blk in m["content"]:
            if blk.get("type") == "tool_use":
                tool_use_id = blk["id"]
    assert tool_use_id == call.id
    # And tool_result references the same id.
    found_tool_result = False
    for m in req.messages:
        for blk in m["content"]:
            if blk.get("type") == "tool_result":
                assert blk["tool_use_id"] == tool_use_id
                found_tool_result = True
    assert found_tool_result


def test_openai_adapter_produces_valid_shape():
    s = make_store()
    _seed(s)
    req = to_openai_messages(s)
    msgs = req.messages
    assert msgs[0]["role"] == "system"
    # Some assistant message has tool_calls
    assert any("tool_calls" in m for m in msgs)
    # Some message is role=tool
    assert any(m["role"] == "tool" for m in msgs)


def test_fold_marker_renders_inline():
    s = make_store()
    ids = []
    for i in range(4):
        ids.append(s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"m{i}"}).id)
    s.fold(ids, summary="four greetings", reason="irrelevant")
    req = to_anthropic_messages(s)
    found = False
    for m in req.messages:
        for blk in m["content"]:
            if blk.get("type") == "text" and "[FOLD" in blk.get("text", ""):
                found = True
    assert found
