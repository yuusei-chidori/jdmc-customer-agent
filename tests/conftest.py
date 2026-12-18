from __future__ import annotations

import hashlib
from collections.abc import Callable

import pytest

from jdmc_customer_agent.providers.base import Usage


class FakeProvider:
    def __init__(self, responses: list[str] | None = None, dimensions: int = 4) -> None:
        self.responses = list(responses or [])
        self.dimensions = dimensions
        self.prompts: list[str] = []

    def generate(
        self, *, model: str, prompt: str, json_schema: dict[str, object] | None = None
    ) -> tuple[str, Usage]:
        self.prompts.append(prompt)
        if not self.responses:
            raise AssertionError("fake response exhausted")
        return self.responses.pop(0), Usage(input_tokens=10, output_tokens=5)

    def embed(self, *, model: str, texts: list[str]) -> list[list[float]]:
        vectors = []
        for value in texts:
            digest = hashlib.sha256(value.encode()).digest()
            vector = [float(digest[index] + 1) for index in range(self.dimensions)]
            vectors.append(vector)
        return vectors


@pytest.fixture
def fake_provider_factory() -> Callable[..., FakeProvider]:
    return FakeProvider
