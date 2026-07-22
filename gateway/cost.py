"""Best-effort cost estimation without model-specific request parsing."""

from __future__ import annotations

import json
from typing import Any

from gateway.settings import SchedulerSettings


def estimate_request_cost(body: bytes, settings: SchedulerSettings) -> int:
    """Estimate prompt plus requested output tokens.

    The raw request is always forwarded unchanged. Parsing here is advisory and
    deliberately tolerant so new OpenAI fields and non-JSON endpoints still work.
    """

    try:
        payload: Any = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return settings.default_max_tokens
    if not isinstance(payload, dict):
        return settings.default_max_tokens

    prompt_tokens = payload.get("prompt_tokens")
    if not isinstance(prompt_tokens, int):
        prompt_source = payload.get("messages", payload.get("prompt", payload.get("input", "")))
        try:
            text_length = len(json.dumps(prompt_source, ensure_ascii=False))
        except (TypeError, ValueError):
            text_length = len(str(prompt_source))
        prompt_tokens = max(1, int(text_length / settings.chars_per_token))

    max_tokens = payload.get("max_completion_tokens", payload.get("max_tokens"))
    if not isinstance(max_tokens, int) or max_tokens < 0:
        max_tokens = settings.default_max_tokens
    return max(1, prompt_tokens + max_tokens)


def request_metadata(body: bytes) -> tuple[bool, str | None]:
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return False, None
    if not isinstance(payload, dict):
        return False, None
    streaming = payload.get("stream") is True
    user = payload.get("user")
    return streaming, str(user) if user is not None else None
