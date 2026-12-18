from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from jdmc_customer_agent.providers.base import EmbeddingProvider
from jdmc_customer_agent.schemas import GoldenCase

EMBEDDING_INSTRUCTION = (
    "Represent this Japanese customer inquiry for semantic matching against "
    "customer-service evaluation cases."
)


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("Embedding dimensionsが一致しません")
    denominator = math.sqrt(sum(value * value for value in left)) * math.sqrt(
        sum(value * value for value in right)
    )
    if denominator == 0:
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / denominator


class CoverageEvaluator:
    def __init__(
        self,
        provider: EmbeddingProvider,
        model: str,
        dimensions: int,
        cache_path: Path,
    ) -> None:
        self.provider = provider
        self.model = model
        self.dimensions = dimensions
        self.cache_path = cache_path

    @staticmethod
    def _input(text: str) -> str:
        return f"Instruct: {EMBEDDING_INSTRUCTION}\nQuery: {text}"

    def _validate(self, vectors: list[list[float]]) -> None:
        if any(len(vector) != self.dimensions for vector in vectors):
            raise ValueError(f"Embedding dimensionsは{self.dimensions}である必要があります")

    def index(self, cases: list[GoldenCase], refresh: bool = False) -> list[dict[str, Any]]:
        case_ids = [case.case_id for case in cases]
        if not refresh and self.cache_path.is_file():
            cached = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if (
                cached.get("model") == self.model
                and cached.get("dimensions") == self.dimensions
                and [item["case_id"] for item in cached.get("items", [])] == case_ids
            ):
                return list(cached["items"])
        vectors = self.provider.embed(
            model=self.model, texts=[self._input(case.user_query) for case in cases]
        )
        self._validate(vectors)
        items = [
            {
                "case_id": case.case_id,
                "category": case.category,
                "query": case.user_query,
                "embedding": vector,
            }
            for case, vector in zip(cases, vectors, strict=True)
        ]
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(
                {"model": self.model, "dimensions": self.dimensions, "items": items},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return items

    def evaluate(
        self,
        query: str,
        route_category: str,
        cases: list[GoldenCase],
        top_k: int,
        threshold: float | None,
    ) -> dict[str, Any]:
        items = self.index(cases)
        vectors = self.provider.embed(model=self.model, texts=[self._input(query)])
        self._validate(vectors)
        ranked = sorted(
            (
                {
                    "case_id": item["case_id"],
                    "category": item["category"],
                    "query": item["query"],
                    "similarity": cosine_similarity(vectors[0], item["embedding"]),
                }
                for item in items
            ),
            key=lambda item: item["similarity"],
            reverse=True,
        )[:top_k]
        nearest = ranked[0] if ranked else None
        coverage = (
            "threshold_unset"
            if threshold is None
            else "known"
            if nearest and nearest["similarity"] >= threshold
            else "ood"
        )
        return {
            "query": query,
            "coverage": coverage,
            "ood_threshold": threshold,
            "nearest_case_id": nearest["case_id"] if nearest else None,
            "nearest_category": nearest["category"] if nearest else None,
            "route_category": route_category,
            "routing_match": bool(nearest and nearest["category"] == route_category),
            "top_k": ranked,
        }
