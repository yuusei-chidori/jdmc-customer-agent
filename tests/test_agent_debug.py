from __future__ import annotations

import json
from pathlib import Path

import pytest

from jdmc_customer_agent.cli.main import _diagnostic_status, command_agent, parser
from jdmc_customer_agent.common.settings import Settings
from jdmc_customer_agent.schemas import AgentTrace, ToolCall

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        (
            [{"tool": "search_tenants", "result": {"matches": [], "count": 0}}],
            "SEARCH_ZERO_MATCHES",
        ),
        ([{"tool": "search_tenants", "result": {"matches": [{}], "count": 1}}], "MATCH_FOUND"),
        ([{"tool": "search_tenants", "result": {"error": "bad", "count": 0}}], "TOOL_ERROR"),
    ],
)
def test_debug_distinguishes_retrieval_results(
    results: list[dict[str, object]], expected: str
) -> None:
    trace = AgentTrace(
        run_id="test",
        user_query="質問",
        route_category="tenant_location",
        tool_calls=[ToolCall(tool="search_tenants", arguments={"query": "質問"})],
        tool_results=results,
        final_answer="回答",
    )
    assert _diagnostic_status(trace) == expected
    assert _diagnostic_status(trace.model_copy(update={"tool_calls": []})) == "NO_TOOL_CALL"


def test_interactive_debug_exposes_no_planner_tool_call(
    fake_provider_factory: object,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    plan = json.dumps(
        {
            "route_category": "unknown_or_unsupported",
            "clarification_required": False,
            "tool_calls": [],
        }
    )
    provider = fake_provider_factory([plan, "確認できません。"])  # type: ignore[operator]
    prompts = iter(["瑞香堂は何階ですか？", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(prompts))
    command_agent(Settings(root_dir=ROOT), provider, debug=True)  # type: ignore[arg-type]
    output = capsys.readouterr().out
    assert "診断Trace:" in output
    assert '"planner_plan"' in output
    assert '"status": "NO_TOOL_CALL"' in output
    assert '"retrieval_fallback_used": false' in output
    assert '"executed_tool_calls": []' in output
    assert parser().parse_args(["agent", "--debug"]).debug
