"""Tests for ContextStore: append, archive, fold, supersede, restore."""

import json

import pytest

from chronicle import ChunkInput, ChunkState, ChunkType, ContextStore
from tests.conftest import make_store


def test_append_and_get():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    assert c.id
    assert c.turn == 0
    assert c.state is ChunkState.LIVE
    got = s.get(c.id)
    assert got is not None and got.id == c.id
    assert got.payload == {"text": "hi"}


def test_turn_monotonic():
    s = make_store()
    a = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "1"})
    b = s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "2"})
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "3"})
    assert (a.turn, b.turn, c.turn) == (0, 1, 2)


def test_tool_result_requires_parent():
    s = make_store()
    with pytest.raises(ValueError):
        s.append(type=ChunkType.TOOL_RESULT, payload={"result": "x"})


def test_tool_pair_archive_cascades():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "do it"})
    call = s.append(
        type=ChunkType.TOOL_CALL,
        payload={"name": "weather", "arguments": {"city": "Tokyo"}},
    )
    result = s.append(
        type=ChunkType.TOOL_RESULT,
        parent_id=call.id,
        payload={"result": "23C"},
    )

    s.archive([call.id])
    assert s.get(call.id).state is ChunkState.ARCHIVED
    # cascade: child tool_result is also archived
    assert s.get(result.id).state is ChunkState.ARCHIVED


def test_fold_creates_marker_and_marks_folded():
    s = make_store()
    ids = []
    for i in range(5):
        ids.append(s.append(type=ChunkType.USER_MESSAGE, payload={"text": f"m{i}"}).id)

    marker = s.fold(ids, summary="five greetings", reason="not relevant")
    assert marker.type is ChunkType.FOLD_MARKER
    assert marker.payload["n_turns"] == 5
    for cid in ids:
        assert s.get(cid).state is ChunkState.FOLDED


def test_supersede():
    s = make_store()
    old = s.append(type=ChunkType.TODO_STATE, payload={"items": ["a"]})
    new = s.supersede(
        old.id,
        ChunkInput(type=ChunkType.TODO_STATE, payload={"items": ["a", "b"]}),
    )
    assert s.get(old.id).state is ChunkState.SUPERSEDED
    assert s.get(old.id).superseded_by == new.id
    assert s.get(new.id).state is ChunkState.LIVE


def test_restore_reverses_archive():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "x"})
    s.archive([c.id])
    assert s.get(c.id).state is ChunkState.ARCHIVED
    s.restore([c.id])
    assert s.get(c.id).state is ChunkState.LIVE


def test_audit_log_records_mutations():
    s = make_store()
    c = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "x"})
    s.archive([c.id], reason="cleanup")
    log = s.audit_log()
    actions = [e["action"] for e in log]
    assert "archive" in actions
    assert "append" in actions


def test_jsonl_events_written():
    s = make_store()
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
    lines = s.events_path.read_text().strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["action"] == "append"
    assert parsed["chunk"]["payload"] == {"text": "hi"}


def test_session_isolation_in_query():
    s1 = make_store("s1")
    # second store sharing same db file but different session_id
    s2 = ContextStore.open(s1.db_path, session_id="s2")
    s1.append(type=ChunkType.USER_MESSAGE, payload={"text": "a"})
    s2.append(type=ChunkType.USER_MESSAGE, payload={"text": "b"})
    assert len(s1.all_chunks()) == 1
    assert len(s2.all_chunks()) == 1
    assert s1.all_chunks()[0].payload["text"] == "a"


def test_replay_rebuilds_store_from_jsonl():
    """JSONL events.jsonl is the source of truth; SQLite is a cache."""
    s = make_store("replay_demo")
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "first"})
    a = s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "second"})
    s.archive([a.id], reason="cleanup")
    db = s.db_path
    events = s.events_path
    s.close()

    # Nuke the SQLite cache; rebuild from JSONL.
    db.unlink()
    s2 = ContextStore.replay(events, db, "replay_demo")
    chunks = s2.all_chunks()
    assert len(chunks) == 2
    states = {c.id: c.state for c in chunks}
    assert states[a.id] is ChunkState.ARCHIVED


def test_replay_skips_truncated_trailing_line():
    """A crash mid-write may leave a half-written final line — replay must skip it."""
    s = make_store("trunc_demo")
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "ok"})
    s.close()

    # Append a truncated/garbage line as if the process died mid-write.
    with open(s.events_path, "a") as f:
        f.write('{"action": "append", "chunk":')  # incomplete JSON
    s.db_path.unlink()
    s2 = ContextStore.replay(s.events_path, s.db_path, "trunc_demo")
    assert len(s2.all_chunks()) == 1
