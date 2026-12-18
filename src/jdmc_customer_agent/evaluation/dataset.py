from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from jdmc_customer_agent.schemas import GoldenCase

# Version -> (category counts, difficulty counts). Each version is fixed once reviewed.
EXPECTED_DISTRIBUTIONS = {
    "golden_v001": (
        {
            "tenant_location": 101,
            "tenant_contact": 45,
            "event_info": 60,
            "nearby_facility": 47,
            "compound": 30,
            "clarification": 15,
            "unknown_or_unsupported": 20,
            "small_talk": 1,
        },
        {"easy": 169, "medium": 98, "hard": 52},
    ),
}


class DatasetError(RuntimeError):
    pass


class GoldenDataset:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, require_distribution: bool = True) -> list[GoldenCase]:
        if not self.path.is_file():
            raise DatasetError(
                f"Golden Datasetがありません: {self.path}。代替データは自動生成しません。"
            )
        cases: list[GoldenCase] = []
        try:
            with self.path.open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        cases.append(GoldenCase.model_validate_json(line))
        except (OSError, ValidationError, json.JSONDecodeError) as exc:
            raise DatasetError(f"Golden Datasetの読み込みに失敗しました: {exc}") from exc
        if len({case.case_id for case in cases}) != len(cases):
            raise DatasetError("case_idが重複しています")
        if require_distribution:
            expected = EXPECTED_DISTRIBUTIONS.get(self.path.stem)
            if expected is None:
                raise DatasetError(f"未知のGolden Datasetバージョンです: {self.path.stem}")
            categories = Counter(case.category for case in cases)
            difficulties = Counter(case.difficulty for case in cases)
            if categories != Counter(expected[0]):
                raise DatasetError(f"{self.path.stem} のカテゴリ配分が不正です")
            if difficulties != Counter(expected[1]):
                raise DatasetError(f"{self.path.stem} の難易度配分が不正です")
        return cases
