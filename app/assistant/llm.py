"""The language model behind the assistant: one call, no framework.

Messages and tool calls use Anthropic's Messages format all the way through, so a test (or
another provider later) only has to supply an object with an async `complete` method.
"""

from typing import List, Optional

import httpx

from app.core.config import settings

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"


class LLMError(Exception):
    """The model could not be reached or refused. The message is safe to log, not to show."""


class AnthropicLLM:
    def __init__(self, api_key: str, model: str, max_tokens: int):
        self.api_key, self.model, self.max_tokens = api_key, model, max_tokens

    async def complete(
        self, system: str, messages: List[dict], tools: Optional[List[dict]] = None
    ) -> dict:
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": messages,
        }
        if tools:
            body["tools"] = tools
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.post(
                    API_URL,
                    json=body,
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": API_VERSION,
                    },
                )
        except httpx.HTTPError as e:
            raise LLMError(f"cannot reach the model: {type(e).__name__}") from None
        if r.status_code != 200:
            raise LLMError(f"model answered {r.status_code}: {r.text[:300]}")
        return r.json()


def configured_llm() -> Optional[AnthropicLLM]:
    if not settings.ANTHROPIC_API_KEY:
        return None
    return AnthropicLLM(
        settings.ANTHROPIC_API_KEY,
        settings.ASSISTANT_MODEL,
        settings.ASSISTANT_MAX_TOKENS,
    )
