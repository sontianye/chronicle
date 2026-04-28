"""Tests for the v0.2 agent-callable tool layer."""

from chronicle import ChunkType, anthropic_tools, openai_tools, run_tool
from tests.conftest import make_store


def test_anthropic_tools_have_input_schema():
    tools = anthropic_tools()
    assert len(tools) >= 7
    for t in tools:
        assert t["name"].startswith("context_")
        assert "input_schema" in t
        assert t["input_schema"]["type"] == "object"


def test_openai_tools_have_function_envelope():
    tools = openai_tools()
    for t in tools:
        assert t["type"] == "function"
        assert "name" in t["function"]
        assert "parameters" in t["function"]


def test_dispatch_inspect():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    out = run_tool(s, "context_inspect", {})
    assert out["total_chunks"] == 1
    assert "by_type" in out


def test_dispatch_view_and_audit():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "x"})
    out = run_tool(s, "context_view", {"chunk_id": c.id})
    assert out["id"] == c.id
    aud = run_tool(s, "context_audit", {"chunk_id": c.id})
    assert aud["chunk"]["id"] == c.id


def test_dispatch_dedup():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    out = run_tool(s, "context_dedup", {"chunk_type": "memory_recall"})
    assert len(out["superseded"]) == 1


def test_dispatch_fold_and_restore():
    s = make_store()
    # Build enough turns so the fold range is outside the active tail.
    early_ids = [
        s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"e{i}"}).id for i in range(3)
    ]
    for i in range(8):
        s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"tail{i}"})

    fold = run_tool(
        s,
        "context_fold",
        {"chunk_ids": early_ids, "summary": "early stuff", "reason": "irrelevant"},
    )
    assert fold["n_turns"] == 3

    restore = run_tool(s, "context_restore", {"chunk_ids": early_ids})
    assert restore["restored"] == early_ids


def test_dispatch_query():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "u"})
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "a"})
    out = run_tool(s, "context_query", {"types": ["user_message"]})
    assert out["count"] == 1
    assert out["matches"][0]["type"] == "user_message"


def test_dispatch_unknown_tool_returns_error_dict():
    s = make_store()
    out = run_tool(s, "definitely_not_a_tool", {})
    assert "error" in out


def test_dispatch_missing_required_arg_returns_error_dict():
    s = make_store()
    out = run_tool(s, "context_view", {})
    assert "error" in out
