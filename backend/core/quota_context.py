"""Request-scoped AI context, set by the API layer and read by the providers.

Kept dependency-free so low-level modules can import it without import cycles.
"""
from contextvars import ContextVar

# Account being billed for AI calls made in this request. None = internal call, not metered.
current_account: ContextVar[str | None] = ContextVar("quota_account", default=None)
# The user's effective provider for this request ("ollama" | "gemini"); None = server default.
current_provider: ContextVar[str | None] = ContextVar("quota_provider", default=None)
