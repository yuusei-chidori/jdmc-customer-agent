from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from jdmc_customer_agent.agent.planner import Planner
from jdmc_customer_agent.providers.base import LLMProvider, Usage
from jdmc_customer_agent.schemas import AgentTrace, ToolCall
from jdmc_customer_agent.tools import KnowledgeBase


def _found(result: dict[str, Any]) -> bool:
    return bool(result.get("matches")) or bool(result.get("count"))


class CustomerSupportAgent:
    def __init__(
        self,
        *,
        provider: LLMProvider,
        model: str,
        knowledge: KnowledgeBase,
        prompt_dir: Path,
        current_date: str,
        max_plan_repairs: int = 1,
    ) -> None:
        self.provider = provider
        self.model = model
        self.knowledge = knowledge
        self.current_date = current_date
        self.system_prompt = (prompt_dir / "system.md").read_text(encoding="utf-8")
        self.planner = Planner(provider, model, prompt_dir, max_plan_repairs)

    def _answer(
        self, user_query: str, route_category: str, results: list[dict[str, Any]]
    ) -> tuple[str, Usage]:
        if route_category == "clarification":
            return (
                "恐れ入ります。対象の店舗名・ブランド名・イベント名または目的地を教えていただけますか？",
                Usage(),
            )
        if route_category == "unknown_or_unsupported" and not results:
            return "恐れ入りますが、公開情報として確認できない内容はご案内できません。", Usage()
        if route_category == "small_talk":
            prompt = (
                f"{self.system_prompt}\n問い合わせ: {user_query}\n"
                "お礼・挨拶などの雑談です。店舗やイベントの情報は述べず、一言で応じてから、"
                "ほかにご案内できることがあれば尋ねるよう促してください。回答文だけを返してください。"
            )
            return self.provider.generate(model=self.model, prompt=prompt)
        if results and not any(_found(entry["result"]) for entry in results):
            # 何も見つからなかったときだけ指示する（常に書くと、見つかった値まで「ない」と答える）
            guidance = (
                "検索では何も見つかりませんでした。聞き返さずに、お調べしたが見つからなかった"
                "（取り扱い・該当はないようです）と伝えてください。"
            )
        else:
            guidance = "検索結果が空なら確認できない旨を答えてください。"
        prompt = (
            f"{self.system_prompt}\n基準日: {self.current_date}\n問い合わせ: {user_query}\n"
            f"検索結果: {json.dumps(results, ensure_ascii=False)}\n"
            f"{guidance}回答文だけを返してください。"
        )
        return self.provider.generate(model=self.model, prompt=prompt)

    def run(self, user_query: str) -> AgentTrace:
        started = time.perf_counter()
        plan, plan_usage, invalid_count = self.planner.plan(user_query, self.current_date)
        calls: list[ToolCall] = []
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        duplicates = 0
        for call in plan.tool_calls:
            signature = json.dumps(call.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
            if signature in seen:
                duplicates += 1
                continue
            seen.add(signature)
            calls.append(call)
            try:
                result = self.knowledge.execute(call.tool, call.arguments)
            except (TypeError, ValueError) as exc:
                invalid_count += 1
                result = {"error": str(exc), "matches": [], "count": 0}
            results.append({"tool": call.tool, "result": result})
        answer, answer_usage = self._answer(user_query, plan.route_category, results)
        return AgentTrace(
            run_id=f"agent-{uuid.uuid4().hex[:12]}",
            user_query=user_query,
            route_category=plan.route_category,
            planner_plan=plan,
            tool_calls=calls,
            tool_results=results,
            final_answer=answer.strip(),
            input_tokens=plan_usage.input_tokens + answer_usage.input_tokens,
            output_tokens=plan_usage.output_tokens + answer_usage.output_tokens,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
            invalid_tool_call_count=invalid_count,
            vague_query_repair_count=self.planner.last_vague_repair_count,
            refusal_review_count=self.planner.last_refusal_review_count,
            duplicate_tool_call_count=duplicates,
        )
