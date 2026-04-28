"""Provider adapters for Chronicle.

Each adapter takes a `ContextStore` (or rendered layers) and emits the
wire format for a specific model API. The render layer is shared; the
adapter is just a thin translator.
"""

from .anthropic import to_anthropic_messages
from .openai import to_openai_messages

__all__ = ["to_anthropic_messages", "to_openai_messages"]
