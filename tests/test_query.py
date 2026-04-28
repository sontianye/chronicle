"""Tests for ContextQuery DSL."""

from chronicle import ChunkType, Role
from tests.conftest import make_store


def _seed(s):
    s.append(type=ChunkType.SYSTEM_DIRECTIVE, payload={"text": "be helpful"})
    s.append(type=ChunkType.CONSTRAINT, payload={"text": "no JWT", "severity": "hard"})
    a = s.append(type=ChunkType.USER_MESSAGE, payload={"text": "u1"})
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "a1"})
    s.append(type=ChunkType.USER_MESSAGE, payload={"text": "u2"})
    s.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "a2"})
    return a


def test_filter_by_type():
    s = make_store()
    _seed(s)
    users = s.query.types(ChunkType.USER_MESSAGE).fetch()
    assert len(users) == 2
    assert all(c.type is ChunkType.USER_MESSAGE for c in users)


def test_default_excludes_non_live():
    s = make_store()
    a = _seed(s)
    s.archive([a.id])
    users = s.query.types(ChunkType.USER_MESSAGE).fetch()
    assert len(users) == 1
    # but any_state surfaces the archived one
    all_users = s.query.types(ChunkType.USER_MESSAGE).any_state().fetch()
    assert len(all_users) == 2


def test_turn_range():
    s = make_store()
    _seed(s)
    mid = s.query.turn_range(min_turn=2, max_turn=4).fetch()
    assert all(2 <= c.turn <= 4 for c in mid)


def test_order_and_limit():
    s = make_store()
    _seed(s)
    last_two = s.query.order_by("turn", desc=True).limit(2).fetch()
    assert [c.turn for c in last_two] == [5, 4]


def test_count_independent_of_limit():
    s = make_store()
    _seed(s)
    n = s.query.types(ChunkType.USER_MESSAGE).limit(1).count()
    assert n == 2


def test_first():
    s = make_store()
    _seed(s)
    first = s.query.types(ChunkType.USER_MESSAGE).first()
    assert first is not None
    assert first.payload["text"] == "u1"


def test_role_filter():
    s = make_store()
    _seed(s)
    sys_only = s.query.roles(Role.SYSTEM).fetch()
    assert all(c.role is Role.SYSTEM for c in sys_only)
