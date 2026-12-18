from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class LLMProvider(Protocol):
    def generate(
        self, *, model: str, prompt: str, json_schema: dict[str, object] | None = None
    ) -> tuple[str, Usage]: ...


class EmbeddingProvider(Protocol):
    def embed(self, *, model: str, texts: list[str]) -> list[list[float]]: ...
