from __future__ import annotations

from typing import Protocol


class LLMError(Exception):
    pass


class LLMNotConfiguredError(LLMError):
    pass


class LLMClient(Protocol):
    async def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        response_format: dict | None = None,
    ) -> str: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class NullLLM:
    async def complete(
        self,
        messages: list[dict],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        response_format: dict | None = None,
    ) -> str:
        raise LLMNotConfiguredError(
            "LLM not configured. Set FORGE_LLM_API_KEY and FORGE_LLM_BASE_URL, "
            "or use --fixture for offline skill runs."
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise LLMNotConfiguredError("LLM not configured for embeddings.")
