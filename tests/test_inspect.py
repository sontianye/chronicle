"""Tests for the agentic surface: inspect / view / audit / dedup / explain."""

from chronicle import ChunkType
from tests.conftest import make_store


def test_inspect_returns_summary():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "ok"})
    snap = s.inspect()
    assert snap["total_chunks"] == 2
    assert snap["total_tokens"] > 0
    assert "user_message" in snap["by_type"]


def test_inspect_finds_duplicates():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "user lives in NYC"})
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "user lives in NYC"})
    snap = s.inspect()
    assert snap["duplicates"], "expected duplicate detection"


def test_dedup_supersedes_older_duplicates():
    s = make_store()
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    s.append(type=ChunkType.MEMORY_RECALL, payload={"text": "fact"})
    result = s.dedup(chunk_type=ChunkType.MEMORY_RECALL)
    assert len(result["superseded"]) == 2
    assert result["tokens_reclaimed"] > 0


def test_audit_returns_provenance():
    s = make_store()
    call = s.append(
        type=ChunkType.TOOL_CALL,
        payload={"name": "search", "arguments": {"q": "x"}},
    )
    res = s.append(
        type=ChunkType.TOOL_RESULT,
        parent_id=call.id,
        payload={"result": "ok"},
    )
    info = s.audit(res.id)
    assert info["chunk"]["id"] == res.id
    assert info["parent"]["id"] == call.id
    assert info["audit_entries"]


def test_explain_returns_visible_context():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "first"})
    target = s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "reply"})
    info = s.explain(target.id)
    assert "by_type_examples" in info
    assert info["turn"] == target.turn
