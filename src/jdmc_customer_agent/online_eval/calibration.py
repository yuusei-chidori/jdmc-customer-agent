from __future__ import annotations

from datetime import datetime
from pathlib import Path
from statistics import mean, median

from jdmc_customer_agent.online_eval.coverage import CoverageEvaluator, cosine_similarity
from jdmc_customer_agent.schemas import GoldenCase


def calibrate(evaluator: CoverageEvaluator, cases: list[GoldenCase], reports_dir: Path) -> Path:
    items = evaluator.index(cases)
    nearest_scores: list[float] = []
    for index, item in enumerate(items):
        similarities = [
            cosine_similarity(item["embedding"], other["embedding"])
            for other_index, other in enumerate(items)
            if other_index != index
        ]
        if similarities:
            nearest_scores.append(max(similarities))
    identifier = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = reports_dir / f"ood_calibration_{identifier}.md"
    reports_dir.mkdir(parents=True, exist_ok=True)
    ordered = sorted(nearest_scores)
    percentile_10 = ordered[max(0, int(len(ordered) * 0.1) - 1)] if ordered else 0.0
    content = "\n".join(
        [
            f"# OOD Calibration: {identifier}",
            "",
            "Golden同士（自己一致を除外）のTop-1類似度を集計しました。",
            "Paraphrase / Known / OOD入力を追加して分布を比較し、",
            "人間がthresholdを決定してください。",
            "このレポートはthresholdを自動採用しません。",
            "",
            f"- Cases: {len(nearest_scores)}",
            f"- Minimum: {min(nearest_scores, default=0):.6f}",
            f"- 10th percentile: {percentile_10:.6f}",
            f"- Median: {median(nearest_scores) if nearest_scores else 0:.6f}",
            f"- Mean: {mean(nearest_scores) if nearest_scores else 0:.6f}",
            f"- Maximum: {max(nearest_scores, default=0):.6f}",
            "",
        ]
    )
    path.write_text(content, encoding="utf-8")
    return path
