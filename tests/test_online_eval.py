from __future__ import annotations

from pathlib import Path

import pytest

from jdmc_customer_agent.evaluation.dataset import GoldenDataset
from jdmc_customer_agent.online_eval.coverage import CoverageEvaluator, cosine_similarity

ROOT = Path(__file__).parents[1]


def test_cosine_similarity() -> None:
    assert cosine_similarity([1, 0], [1, 0]) == pytest.approx(1)
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0)
    with pytest.raises(ValueError):
        cosine_similarity([1], [1, 2])


def test_embedding_generation_top_k_threshold_and_routing(
    tmp_path: Path, fake_provider_factory: object
) -> None:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[:4]
    provider = fake_provider_factory(dimensions=4)  # type: ignore[operator]
    evaluator = CoverageEvaluator(provider, "embedding", 4, tmp_path / "index.json")
    result = evaluator.evaluate(
        cases[0].user_query, cases[0].category, cases, top_k=3, threshold=None
    )
    assert len(result["top_k"]) == 3
    assert result["top_k"][0]["case_id"] == cases[0].case_id
    assert result["coverage"] == "threshold_unset"
    assert result["routing_match"] is True
    known = evaluator.evaluate(
        cases[0].user_query, cases[0].category, cases, top_k=3, threshold=0.99
    )
    assert known["coverage"] == "known"


def test_embedding_dimension_validation(tmp_path: Path, fake_provider_factory: object) -> None:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[:1]
    provider = fake_provider_factory(dimensions=3)  # type: ignore[operator]
    evaluator = CoverageEvaluator(provider, "embedding", 4, tmp_path / "index.json")
    with pytest.raises(ValueError, match="dimensions"):
        evaluator.index(cases)
