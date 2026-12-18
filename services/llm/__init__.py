"""Single entry point for LLM calls: services.llm.complete(task, ...)."""
from services.llm.client import (
    LLMResult,
    LLMUnavailableError,
    RateLimitExhaustedError,
    complete,
    is_available,
)

__all__ = ["complete", "is_available", "LLMResult", "LLMUnavailableError", "RateLimitExhaustedError"]
