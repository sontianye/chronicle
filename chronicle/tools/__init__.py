"""Agent-callable tool schemas + dispatcher.

This is the v0.2 agentic surface: the same `inspect / view / audit / dedup
/ fold / restore / explain` operations that humans can call on a store
are also exposed as JSON-schema-typed tools the *agent itself* can call
through Anthropic / OpenAI tool use.

Two-step usage:

    from chronicle.tools import anthropic_tools, run_tool

    # 1. Pass these to the model along with your other tools.
    tools = anthropic_tools()

    # 2. When the model calls one back, dispatch it.
    result = run_tool(store, name="context_inspect", arguments={})

The dispatcher returns plain JSON-serialisable Python so it drops cleanly
into a tool_result block.
"""

from .dispatcher import run_tool
from .schemas import (
    TOOL_DEFINITIONS,
    ToolDefinition,
    anthropic_tools,
    openai_tools,
)

__all__ = [
    "TOOL_DEFINITIONS",
    "ToolDefinition",
    "anthropic_tools",
    "openai_tools",
    "run_tool",
]
