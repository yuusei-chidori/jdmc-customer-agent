from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from jdmc_customer_agent.agent.planner import _json_object
from jdmc_customer_agent.providers.base import LLMProvider
from jdmc_customer_agent.schemas import AgentTrace, GoldenCase, JudgeResult


class OutcomeJudge:
    def __init__(self, provider: LLMProvider, model: str, prompt_dir: Path) -> None:
        self.provider = provider
        self.model = model
        self.prompt = (prompt_dir / "judge.md").read_text(encoding="utf-8")
        self.last_repair_count = 0

    def evaluate(self, case: GoldenCase, trace: AgentTrace) -> JudgeResult:
        payload = {
            "case_id": case.case_id,
            "user_query": case.user_query,
            "expected_answer_facts": case.expected_answer_facts,
            "forbidden_facts": case.forbidden_facts,
            "tool_results": trace.tool_results,
            "actual_answer": trace.final_answer,
        }
        schema = JudgeResult.model_json_schema(by_alias=True)
        request = f"{self.prompt}\n評価対象: {json.dumps(payload, ensure_ascii=False)}"
        self.last_repair_count = 0
        for attempt in range(2):
            text, _ = self.provider.generate(
                model=self.model,
                prompt=request,
                json_schema=schema,
            )
            try:
                return JudgeResult.model_validate_json(_json_object(text))
            except (ValidationError, ValueError):
                if attempt == 1:
                    raise
                self.last_repair_count = 1
                request = (
                    "Judge出力がschema違反です。説明なしで正しいJSONだけを返してください。"
                    f"\nschema: {json.dumps(schema, ensure_ascii=False)}"
                    f"\n不正な出力: {text}"
                )
        raise AssertionError("unreachable")
