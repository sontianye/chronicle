"""05 — Auditing any decision.

After the agent does something weird, you want to know exactly what was
in its working memory at that moment. store.audit(chunk_id) returns the
chunk plus all related provenance: parent, children, audit-log entries.
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkType, ContextStore


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="audit_demo")

    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "Search for X."})
    call = store.append(
        type=ChunkType.TOOL_CALL,
        payload={"name": "search", "arguments": {"q": "X"}},
        source="planner.v1",
    )
    store.append(
        type=ChunkType.TOOL_RESULT,
        parent_id=call.id,
        payload={"result": "no hits"},
    )
    decision = store.append(
        type=ChunkType.ASSISTANT_MESSAGE,
        payload={"text": "I couldn't find X."},
        source="responder.v1",
    )

    # ... later, archive the failing tool call.
    store.archive([call.id], by="cleanup", reason="dead branch")

    print("=== Audit the assistant decision ===")
    print(json.dumps(store.audit(decision.id), indent=2))

    print("\n=== Audit the tool call (archived) ===")
    print(json.dumps(store.audit(call.id), indent=2))

    print("\n=== Explain ===")
    print(json.dumps(store.explain(decision.id), indent=2))


if __name__ == "__main__":
    main()
