from __future__ import annotations

import json
import re
from typing import Any

from forge.config import get_settings
from forge.llm.base import LLMError, LLMNotConfiguredError
from forge.llm.openai_compat import get_llm_client


class CoachLLMError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def parse_json_content(text: str) -> dict:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("Could not parse JSON from model output")


async def llm_json(messages: list[dict], *, fixture: dict | None = None) -> dict:
    if fixture is not None:
        return fixture
    client = get_llm_client()
    settings = get_settings()
    try:
        try:
            content = await client.complete(
                messages,
                model=settings.llm_model,
                temperature=0.2,
                response_format={"type": "json_object"},
            )
        except LLMError:
            content = await client.complete(
                messages,
                model=settings.llm_model,
                temperature=0.2,
            )
    except LLMNotConfiguredError as e:
        raise CoachLLMError(
            "llm_not_configured",
            "LLM not configured. Set FORGE_LLM_BASE_URL and FORGE_LLM_API_KEY "
            "(xAI: https://api.x.ai/v1).",
        ) from e
    except LLMError as e:
        raise CoachLLMError("llm_error", str(e)) from e
    try:
        return parse_json_content(content)
    except Exception as e:
        raise CoachLLMError("llm_parse", f"Could not parse model JSON: {e}") from e
