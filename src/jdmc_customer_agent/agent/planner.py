from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, get_args

import yaml
from pydantic import ValidationError

from jdmc_customer_agent.providers.base import LLMProvider, Usage
from jdmc_customer_agent.schemas import AgentPlan
from jdmc_customer_agent.schemas.models import VAGUE_QUERY_ERROR, ToolName, planner_json_schema
from jdmc_customer_agent.tools import KnowledgeBase


def _json_object(text: str) -> str:
    stripped = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.DOTALL)
    if fenced:
        return fenced.group(1)
    start, end = stripped.find("{"), stripped.rfind("}")
    if start < 0 or end < start:
        raise ValueError("JSON objectが見つかりません")
    return stripped[start : end + 1]


class PlanningError(RuntimeError):
    pass


def _refuses_without_search(plan: AgentPlan) -> bool:
    return plan.route_category == "unknown_or_unsupported" and not plan.tool_calls


def _only_vague_query(exc: Exception) -> bool:
    """差し戻し理由が曖昧な検索語だけか。直せた場合は無効なTool呼び出しに数えない。"""
    if not isinstance(exc, ValidationError):
        return False
    errors = exc.errors()
    return bool(errors) and all(VAGUE_QUERY_ERROR in str(error["msg"]) for error in errors)


def _error_summary(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(str(error["msg"]) for error in exc.errors()[:3])
    return str(exc)


def tool_parameters(tool: str) -> set[str]:
    signature = inspect.signature(getattr(KnowledgeBase, tool))
    return set(signature.parameters) - {"self"}


def _validate_tool_descriptions(tools: dict[str, Any]) -> None:
    """改善候補で編集されるため、Tool名と引数名が実装と一致することを読み込み時に検証する。"""
    expected = set(get_args(ToolName))
    if set(tools) != expected:
        raise ValueError(f"tool_descriptions.yamlのTool一覧が実装と不一致です: {sorted(tools)}")
    for name, spec in tools.items():
        unknown = set(spec.get("arguments") or {}) - tool_parameters(name)
        if unknown:
            raise ValueError(f"{name}: 実装にない引数です: {sorted(unknown)}")


def load_planner_guide(config_dir: Path) -> str:
    """routing・Tool説明・Few-shotから、Plannerへ渡す説明文を組み立てる。"""
    routing = yaml.safe_load((config_dir / "routing.yaml").read_text(encoding="utf-8"))
    tools = yaml.safe_load((config_dir / "tool_descriptions.yaml").read_text(encoding="utf-8"))
    examples = json.loads((config_dir / "few_shot.json").read_text(encoding="utf-8"))
    _validate_tool_descriptions(tools)
    lines = ["## 問い合わせの分類（route_category）"]
    lines += [f"- {name}: {text}" for name, text in routing["categories"].items()]
    lines += ["", "## 利用可能なTool（arguments には次の引数名だけを使う）"]
    for name, spec in tools.items():
        lines.append(f"- {name}: {spec['description']}")
        arguments = spec.get("arguments") or {}
        if not arguments:
            lines.append("  - 引数なし（arguments は {}）")
        lines += [f"  - {argument}: {text}" for argument, text in arguments.items()]
    lines += ["", "## 例"]
    for example in examples:
        try:
            AgentPlan.model_validate(example["plan"])
        except ValidationError as exc:
            raise ValueError(f"few_shot.jsonの例が不正です: {example['user_query']}") from exc
        lines.append(f"問い合わせ: {example['user_query']}")
        lines.append(f"出力: {json.dumps(example['plan'], ensure_ascii=False)}")
    return "\n".join(lines)


class Planner:
    def __init__(
        self,
        provider: LLMProvider,
        model: str,
        prompt_dir: Path,
        max_repairs: int = 1,
        config_dir: Path | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.prompt = (prompt_dir / "planner.md").read_text(encoding="utf-8")
        # 検索せずに断るPlanへの確認文。判断はModelに任せ、Toolを足すことはしない（AGENT-001）
        self.refusal_review = (prompt_dir / "refusal_review.md").read_text(encoding="utf-8")
        self.guide = load_planner_guide(config_dir or prompt_dir.parent / "config")
        self.max_repairs = max_repairs
        self.last_vague_repair_count = 0
        self.last_refusal_review_count = 0

    def plan(self, user_query: str, current_date: str) -> tuple[AgentPlan, Usage, int]:
        schema = planner_json_schema()
        base_request = (
            f"{self.prompt}\n{self.guide}\n\n基準日: {current_date}\n問い合わせ: {user_query}"
        )
        request = base_request
        total = Usage()
        invalid_count = 0
        self.last_vague_repair_count = 0
        self.last_refusal_review_count = 0
        for attempt in range(self.max_repairs + 1):
            text, usage = self.provider.generate(
                model=self.model, prompt=request, json_schema=schema
            )
            total = Usage(
                total.input_tokens + usage.input_tokens,
                total.output_tokens + usage.output_tokens,
            )
            try:
                plan = AgentPlan.model_validate_json(_json_object(text))
            except (ValidationError, ValueError) as exc:
                if _only_vague_query(exc):
                    self.last_vague_repair_count += 1
                else:
                    invalid_count += 1
                if attempt == self.max_repairs:
                    raise PlanningError("Planner出力を検証できませんでした") from exc
                # 修正には元の問い合わせと理由が必要（指示語の検索を聞き返しに直す場合など）
                request = (
                    f"{base_request}\n\n前回の出力は不正でした。理由: {_error_summary(exc)}\n"
                    f"不正な出力: {text}\n説明を加えず、正しいJSONだけを返してください。"
                )
                continue
            if _refuses_without_search(plan):
                plan, total = self._review_refusal(base_request, text, plan, schema, total)
            return plan, total, invalid_count
        raise AssertionError("unreachable")

    def _review_refusal(
        self,
        base_request: str,
        text: str,
        plan: AgentPlan,
        schema: dict[str, Any],
        total: Usage,
    ) -> tuple[AgentPlan, Usage]:
        """検索せずに断るPlanを1回だけ見直させる。見直し結果が不正なら元のPlanを使う。"""
        self.last_refusal_review_count = 1
        request = (
            f"{base_request}\n\n前回の出力: {text}\n{self.refusal_review}\n"
            "説明を加えず、JSONだけを返してください。"
        )
        reviewed, usage = self.provider.generate(
            model=self.model, prompt=request, json_schema=schema
        )
        total = Usage(
            total.input_tokens + usage.input_tokens, total.output_tokens + usage.output_tokens
        )
        try:
            return AgentPlan.model_validate_json(_json_object(reviewed)), total
        except (ValidationError, ValueError):
            return plan, total
