from __future__ import annotations

import json
from pathlib import Path

from jdmc_customer_agent.agent import CustomerSupportAgent
from jdmc_customer_agent.tools import KnowledgeBase

ROOT = Path(__file__).parents[2]


def test_agent_plan_tool_answer_trace(fake_provider_factory: object) -> None:
    plan = json.dumps(
        {
            "route_category": "tenant_location",
            "clarification_required": False,
            "tool_calls": [{"tool": "search_tenants", "arguments": {"query": "瑞香堂"}}],
        }
    )
    provider = fake_provider_factory([plan, "瑞香堂は1階化粧品売場にございます。"])  # type: ignore[operator]
    trace = CustomerSupportAgent(
        provider=provider,
        model="agent",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-11-01",
    ).run("瑞香堂は何階ですか？")
    assert trace.route_category == "tenant_location"
    assert trace.tool_results[0]["result"]["count"] >= 1
    assert "1階" in trace.final_answer
