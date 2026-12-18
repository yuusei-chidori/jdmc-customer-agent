from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from jdmc_customer_agent.agent.planner import _json_object
from jdmc_customer_agent.providers.base import LLMProvider


class GoldenCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_query: str
    expected_answer_facts: list[str]
    expected_tools: list[str]
    expected_category: str
    forbidden_facts: list[str]
    review_status: str = "human_review_required"


def save_ood_candidate(provider: LLMProvider, model: str, query: str, candidates_dir: Path) -> Path:
    prompt = (
        "次の新規問い合わせについて、評価ケース候補をJSONで作成してください。"
        "確認不能な事実は期待事実に含めず、review_statusはhuman_review_requiredとしてください。"
        f"\n問い合わせ: {query}"
    )
    text, _ = provider.generate(
        model=model, prompt=prompt, json_schema=GoldenCandidate.model_json_schema()
    )
    candidate = GoldenCandidate.model_validate_json(_json_object(text))
    candidates_dir.mkdir(parents=True, exist_ok=True)
    path = candidates_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.jsonl"
    path.write_text(json.dumps(candidate.model_dump(), ensure_ascii=False) + "\n", encoding="utf-8")
    return path
