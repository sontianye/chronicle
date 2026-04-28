"""Tests for v0.3: search, importance, metrics."""

import pytest

from chronicle import DEFAULT_IMPORTANCE, ChunkType, infer_importance, run_tool
from chronicle.chunk import ChunkState
from tests.conftest import make_store

# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def test_search_finds_matching_chunk():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "The capital of France is Paris."})
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "Python uses indentation."})
    results = s.search("France")
    assert len(results) == 1
    assert "Paris" in results[0].payload["text"]


def test_search_returns_empty_for_no_match():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hello world"})
    assert s.search("quantum") == []


def test_search_filters_by_type():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "Python tip: use list comprehensions."})
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "Python question here."})
    results = s.search("Python", types=[ChunkType.MEMORY_RECALL])
    assert all(c.type is ChunkType.MEMORY_RECALL for c in results)
    assert len(results) == 1


def test_search_respects_state_filter():
    s = make_store()
    c = s.append(type=ChunkType.FINDING, payload={"text": "Important finding about X."})
    s.archive([c.id], reason="test")
    # Default: live only — should not return archived
    assert s.search("finding") == []
    # Explicit archived
    results = s.search("finding", states=[ChunkState.ARCHIVED])
    assert len(results) == 1


def test_search_multi_word_payload():
    s = make_store()
    s.append(
        type=ChunkType.MEMORY_RECALL,
        payload={"summary": "Deep learning", "details": "attention mechanism improves NLP tasks"},
    )
    results = s.search("attention")
    assert len(results) == 1


def test_search_empty_query_returns_empty():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hello"})
    assert s.search("") == []
    assert s.search("   ") == []


# ---------------------------------------------------------------------------
# Importance
# ---------------------------------------------------------------------------


def test_default_importance_system_directive_is_pinned():
    assert DEFAULT_IMPORTANCE[ChunkType.SYSTEM_DIRECTIVE] == 1.0


def test_default_importance_tool_result_is_low():
    assert DEFAULT_IMPORTANCE[ChunkType.TOOL_RESULT] < 0.5


def test_infer_importance_uses_default():
    assert infer_importance(ChunkType.SYSTEM_DIRECTIVE) == 1.0
    assert infer_importance(ChunkType.TOOL_RESULT) == DEFAULT_IMPORTANCE[ChunkType.TOOL_RESULT]


def test_infer_importance_respects_override():
    assert infer_importance(ChunkType.SYSTEM_DIRECTIVE, override=0.1) == 0.1


def test_append_uses_infer_importance():
    s = make_store()
    c = s.append(type=ChunkType.SYSTEM_DIRECTIVE, payload={"text": "Be concise."})
    assert c.importance == 1.0  # pinned by default

    c2 = s.append(
        type=ChunkType.TOOL_RESULT,
        payload={"text": "ok"},
        parent_id=s.append(type=ChunkType.TOOL_CALL, payload={"name": "f", "args": {}}).id,
    )
    assert c2.importance == DEFAULT_IMPORTANCE[ChunkType.TOOL_RESULT]


def test_set_importance():
    s = make_store()
    c = s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    s.set_importance([c.id], 1.0, reason="critical fact")
    updated = s.get(c.id)
    assert updated.importance == 1.0


def test_pin():
    s = make_store()
    c = s.append(type=ChunkType.FINDING, payload={"text": "key finding"})
    s.pin([c.id])
    assert s.get(c.id).importance == 1.0


def test_set_importance_invalid_raises():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    with pytest.raises(ValueError):
        s.set_importance([c.id], 1.5)
    with pytest.raises(ValueError):
        s.set_importance([c.id], -0.1)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def test_metrics_empty_store():
    s = make_store()
    m = s.metrics()
    assert m["total_chunks"] == 0
    assert m["live_chunks"] == 0
    assert m["total_tokens_live"] == 0


def test_metrics_basic():
    s = make_store()
    s.append(type=ChunkType.SYSTEM_DIRECTIVE, payload={"text": "Be helpful."})
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "Hello."})
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "Hi there."})
    m = s.metrics()
    assert m["live_chunks"] == 3
    assert m["total_tokens_live"] > 0
    assert "system_directive" in m["tokens_by_layer"]
    assert m["tokens_by_layer"]["system_directive"] > 0
    assert m["by_type"]["system_directive"] == 1
    assert m["current_turn"] == 2


def test_metrics_pinned_count():
    s = make_store()
    s.append(type=ChunkType.SYSTEM_DIRECTIVE, payload={"text": "directive"})
    c2 = s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    s.pin([c2.id])
    m = s.metrics()
    # system_directive has default importance 1.0, plus we pinned c2
    assert m["pinned_chunks"] == 2


def test_metrics_folded_groups():
    s = make_store()
    early = [
        s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"old{i}"}).id for i in range(3)
    ]
    for i in range(8):
        s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"recent{i}"})
    s.fold(early, summary="old chat", reason="cleanup")
    m = s.metrics()
    assert m["folded_groups"] == 1


# ---------------------------------------------------------------------------
# Tool dispatch
# ---------------------------------------------------------------------------


def test_tool_search_returns_matches():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "The Eiffel Tower is in Paris."})
    out = run_tool(s, "context_search", {"query": "Eiffel"})
    assert out["count"] == 1
    assert out["matches"][0]["type"] == "memory_recall"


def test_tool_search_no_match():
    s = make_store()
    out = run_tool(s, "context_search", {"query": "nonexistent"})
    assert out["count"] == 0


def test_tool_search_missing_query_returns_error():
    s = make_store()
    out = run_tool(s, "context_search", {})
    assert "error" in out


def test_tool_set_importance():
    s = make_store()
    c = s.append(type=ChunkType.FINDING, payload={"text": "key"})
    out = run_tool(s, "context_set_importance", {"chunk_ids": [c.id], "importance": 0.9})
    assert out["updated"] == 1
    assert s.get(c.id).importance == 0.9


def test_tool_set_importance_invalid():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    out = run_tool(s, "context_set_importance", {"chunk_ids": [c.id], "importance": 2.0})
    assert "error" in out


def test_tool_metrics():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    out = run_tool(s, "context_metrics", {})
    assert out["live_chunks"] == 1
    assert "tokens_by_layer" in out
    assert "importance_p50" in out
