from __future__ import annotations

import json
from pathlib import Path
from typing import get_args

import pytest

from jdmc_customer_agent.agent.planner import Planner, PlanningError
from jdmc_customer_agent.agent.runtime import CustomerSupportAgent
from jdmc_customer_agent.schemas import AgentPlan
from jdmc_customer_agent.schemas.models import TOOL_ARGUMENTS, RouteCategory, planner_json_schema
from jdmc_customer_agent.tools import KnowledgeBase

ROOT = Path(__file__).parents[1]


def _plan(tool_calls: list[dict[str, object]], route: str = "tenant_location") -> str:
    return json.dumps(
        {
            "route_category": route,
            "clarification_required": False,
            "tool_calls": tool_calls,
        }
    )


def _no_tool_plan() -> str:
    # データ系Routeはツール0件を許さないため、ツールなしは対象外Routeで表す
    return _plan([], route="unknown_or_unsupported")


def test_planner_structured_output_validation(fake_provider_factory: object) -> None:
    provider = fake_provider_factory([_clarification_plan()])  # type: ignore[operator]
    plan, _, invalid = Planner(provider, "model", ROOT / "agent" / "prompts").plan(
        "質問", "2026-09-12"
    )
    assert isinstance(plan, AgentPlan)
    assert invalid == 0


def test_invalid_planner_output_repair(fake_provider_factory: object) -> None:
    provider = fake_provider_factory(["not json", _clarification_plan()])  # type: ignore[operator]
    _, _, invalid = Planner(provider, "model", ROOT / "agent" / "prompts").plan(
        "質問", "2026-09-12"
    )
    assert invalid == 1


def test_invalid_planner_output_has_finite_retry(fake_provider_factory: object) -> None:
    provider = fake_provider_factory(["bad", "still bad"])  # type: ignore[operator]
    with pytest.raises(PlanningError):
        Planner(provider, "model", ROOT / "agent" / "prompts", max_repairs=1).plan(
            "質問", "2026-09-12"
        )


def test_duplicate_tool_detection(fake_provider_factory: object) -> None:
    call = {"tool": "search_tenants", "arguments": {"query": "瑞香堂"}}
    provider = fake_provider_factory([_plan([call, call]), "瑞香堂は1階です。"])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("瑞香堂は何階？")
    assert trace.duplicate_tool_call_count == 1
    assert len(trace.tool_calls) == 1
    assert trace.input_tokens == 20


def test_known_brand_does_not_trigger_tool_without_planner_call(
    fake_provider_factory: object,
) -> None:
    provider = fake_provider_factory([_no_tool_plan(), "確認できません。"])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("瑞香堂は何階ですか？")
    assert trace.planner_plan is not None
    assert trace.planner_plan.tool_calls == []
    assert trace.tool_calls == []
    assert trace.tool_results == []
    assert not trace.retrieval_fallback_used


def test_zero_result_is_not_replaced_by_automatic_search(fake_provider_factory: object) -> None:
    wrong = {"tool": "search_tenants", "arguments": {"query": "存在しない店"}}
    provider = fake_provider_factory([_plan([wrong]), "確認できません。"])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("ペルル・ド・ニュイ ボーテはどこですか？")
    assert not trace.retrieval_fallback_used
    assert trace.tool_results[0]["result"]["count"] == 0
    assert len(trace.tool_results) == 1


def test_store_address_tool_uses_curated_data_when_planned(fake_provider_factory: object) -> None:
    call = {"tool": "get_store_info", "arguments": {}}
    answer = "住所は東京都みどり区みどり野2丁目4番1号です。"
    provider = fake_provider_factory([_plan([call]), answer])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("JDMCの住所を教えてください")
    assert not trace.retrieval_fallback_used
    assert len(trace.tool_calls) == 1
    assert trace.tool_calls[0].tool == "get_store_info"
    assert trace.tool_results[0]["result"]["matches"][0]["source_ids"] == ["SRC_STORE"]


def test_store_address_does_not_trigger_tool_without_planner_call(
    fake_provider_factory: object,
) -> None:
    provider = fake_provider_factory([_no_tool_plan(), "確認できません。"])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("JDMC百貨店の住所を教えてください")
    assert trace.tool_calls == []
    assert trace.tool_results == []
    assert not trace.retrieval_fallback_used


def test_unknown_query_has_no_tool_without_planner_call(fake_provider_factory: object) -> None:
    provider = fake_provider_factory([_no_tool_plan(), "確認できません。"])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("存在しないお店は何階ですか？")
    assert not trace.retrieval_fallback_used
    assert trace.tool_calls == []


def test_data_route_without_tools_is_rejected_not_auto_searched(
    fake_provider_factory: object,
) -> None:
    provider = fake_provider_factory([_plan([]), _plan([])])  # type: ignore[operator]
    with pytest.raises(PlanningError):
        Planner(provider, "model", ROOT / "agent" / "prompts", max_repairs=1).plan(
            "瑞香堂は何階ですか？", "2026-09-12"
        )
    repair = provider.prompts[1]  # type: ignore[attr-defined]
    assert "前回の出力は不正でした" in repair
    assert "問い合わせ: 瑞香堂は何階ですか？" in repair
    assert "must call at least one tool" in repair


@pytest.mark.parametrize(
    "call",
    [
        {"tool": "get_tenant_contact", "arguments": {"tenant_name": "KTL"}},
        {"tool": "search_tenants", "arguments": {}},
        {"tool": "search_events", "arguments": {"month": 13}},
        {"tool": "search_events", "arguments": {"start_date": "9月1日"}},
        {"tool": "search_nearby_facilities", "arguments": {"category": "station"}},
        {"tool": "get_store_info", "arguments": {"store_name": "JDMC百貨店"}},
    ],
)
def test_invalid_tool_arguments_are_rejected(call: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        AgentPlan.model_validate(
            {
                "route_category": "tenant_location",
                "clarification_required": False,
                "tool_calls": [call],
            }
        )


def test_null_arguments_are_dropped() -> None:
    plan = AgentPlan.model_validate(
        {
            "route_category": "tenant_location",
            "clarification_required": False,
            "tool_calls": [
                {"tool": "search_tenants", "arguments": {"query": "KTL", "floor": None}}
            ],
        }
    )
    assert plan.tool_calls[0].arguments == {"query": "KTL"}


def test_planner_schema_covers_every_tool_and_route() -> None:
    schema = planner_json_schema()
    routes = {
        route
        for variant in schema["anyOf"]
        for route in variant["properties"]["route_category"]["enum"]
    }
    assert routes == set(get_args(RouteCategory))
    data = schema["anyOf"][0]["properties"]["tool_calls"]
    assert data["minItems"] == 1
    tools = {variant["properties"]["tool"]["enum"][0] for variant in data["items"]["anyOf"]}
    assert tools == set(TOOL_ARGUMENTS)


def test_planner_schema_avoids_regex_classes_ollama_cannot_parse() -> None:
    # Ollamaのgrammar変換は \d などの省略記法でschema全体を拒否する
    assert "\\d" not in json.dumps(planner_json_schema())


@pytest.mark.parametrize(
    ("call", "valid"),
    [
        ({"tool": "search_tenants", "arguments": {"query": "あのお店"}}, False),
        ({"tool": "get_tenant_contact", "arguments": {"query": "電話番号"}}, False),
        ({"tool": "get_tenant_contact", "arguments": {"query": "問い合わせ先"}}, False),
        (
            {
                "tool": "search_nearby_facilities",
                "arguments": {"query": "そこへ", "category": "station"},
            },
            False,
        ),
        ({"tool": "search_events", "arguments": {"query": "イベント"}}, False),
        ({"tool": "search_events", "arguments": {"query": "イベント", "month": 9}}, True),
        ({"tool": "get_tenant_contact", "arguments": {"query": "KTL"}}, True),
        ({"tool": "search_tenants", "arguments": {"query": "婦人服売場"}}, True),
    ],
)
def test_vague_query_without_a_specific_filter_is_rejected(
    call: dict[str, object], valid: bool
) -> None:
    plan = {
        "route_category": "tenant_location",
        "clarification_required": False,
        "tool_calls": [call],
    }
    if valid:
        AgentPlan.model_validate(plan)
    else:
        with pytest.raises(ValueError, match="対象を特定できません"):
            AgentPlan.model_validate(plan)


def _vague_plan() -> str:
    return _plan([{"tool": "search_tenants", "arguments": {"query": "あのお店"}}])


def _clarification_plan() -> str:
    return json.dumps(
        {"route_category": "clarification", "clarification_required": True, "tool_calls": []}
    )


def test_corrected_vague_query_is_not_an_invalid_tool_call(fake_provider_factory: object) -> None:
    provider = fake_provider_factory([_vague_plan(), _clarification_plan()])  # type: ignore[operator]
    planner = Planner(provider, "model", ROOT / "agent" / "prompts")
    plan, _, invalid = planner.plan("あのお店は何階ですか？", "2026-09-12")
    assert plan.route_category == "clarification"
    assert invalid == 0
    assert planner.last_vague_repair_count == 1


def test_other_repairs_still_count_as_invalid(fake_provider_factory: object) -> None:
    bad_argument = _plan([{"tool": "get_tenant_contact", "arguments": {"tenant_name": "KTL"}}])
    provider = fake_provider_factory([bad_argument, _clarification_plan()])  # type: ignore[operator]
    planner = Planner(provider, "model", ROOT / "agent" / "prompts")
    _, _, invalid = planner.plan("KTLの電話番号は？", "2026-09-12")
    assert invalid == 1
    assert planner.last_vague_repair_count == 0


def test_agent_trace_records_vague_repairs(fake_provider_factory: object) -> None:
    provider = fake_provider_factory([_vague_plan(), _clarification_plan()])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("あのお店は何階ですか？")
    assert trace.invalid_tool_call_count == 0
    assert trace.vague_query_repair_count == 1
    assert trace.route_category == "clarification"


def _events_2027() -> str:
    call = {"tool": "search_events", "arguments": {"start_date": "2027-01-01"}}
    return _plan([call], route="unknown_or_unsupported")


@pytest.mark.parametrize(
    ("review", "searches"),
    [(_events_2027(), True), (_no_tool_plan(), False), ("not json", False)],
)
def test_refusal_without_search_is_reviewed_once(
    fake_provider_factory: object, review: str, searches: bool
) -> None:
    provider = fake_provider_factory([_no_tool_plan(), review])  # type: ignore[operator]
    planner = Planner(provider, "model", ROOT / "agent" / "prompts")
    plan, _, invalid = planner.plan("2027年1月のイベントを教えてください。", "2026-09-12")
    assert bool(plan.tool_calls) is searches
    assert invalid == 0
    assert planner.last_refusal_review_count == 1
    assert "検索せずに案内できないと判断しています" in provider.prompts[1]  # type: ignore[attr-defined]


def test_plans_that_search_or_clarify_are_not_reviewed(fake_provider_factory: object) -> None:
    for response in (_events_2027(), _clarification_plan()):
        provider = fake_provider_factory([response])  # type: ignore[operator]
        planner = Planner(provider, "model", ROOT / "agent" / "prompts")
        planner.plan("質問", "2026-09-12")
        assert planner.last_refusal_review_count == 0


def test_trace_records_the_refusal_review(fake_provider_factory: object) -> None:
    provider = fake_provider_factory([_no_tool_plan(), _no_tool_plan()])  # type: ignore[operator]
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-09-12",
    )
    trace = agent.run("従業員専用の警備室の内線番号を教えてください。")
    assert trace.refusal_review_count == 1
    assert trace.tool_calls == []


def test_small_talk_answers_without_tools(fake_provider_factory: object) -> None:
    provider = fake_provider_factory(  # type: ignore[operator]
        [_plan([], route="small_talk"), "どういたしまして。"]
    )
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-11-01",
    )
    trace = agent.run("ありがとう")
    assert trace.route_category == "small_talk"
    assert trace.tool_calls == []
    assert trace.final_answer == "どういたしまして。"
    assert "検索結果: " not in provider.prompts[-1]


def test_small_talk_plan_cannot_call_tools() -> None:
    with pytest.raises(ValueError):
        AgentPlan.model_validate(
            {
                "route_category": "small_talk",
                "clarification_required": False,
                "tool_calls": [{"tool": "search_tenants", "arguments": {"query": "KTL"}}],
            }
        )


def test_empty_results_are_answered_without_asking_back(fake_provider_factory: object) -> None:
    provider = fake_provider_factory(  # type: ignore[operator]
        [_plan([{"tool": "search_tenants", "arguments": {"query": "いもまる"}}]), "ないようです。"]
    )
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-11-01",
    )
    agent.run("いもまるはどこで買えますか？")
    assert "聞き返さず" in provider.prompts[-1]


def test_found_results_do_not_get_the_not_found_guidance(fake_provider_factory: object) -> None:
    # 常に「ないようです」と指示すると、見つかった電話番号まで「ない」と答えてしまう
    provider = fake_provider_factory(  # type: ignore[operator]
        [_plan([{"tool": "get_tenant_contact", "arguments": {"query": "ZUIKODO"}}]), "回答"]
    )
    agent = CustomerSupportAgent(
        provider=provider,
        model="model",
        knowledge=KnowledgeBase(ROOT / "data"),
        prompt_dir=ROOT / "agent" / "prompts",
        current_date="2026-11-01",
    )
    agent.run("ZUIKODOの内線番号は？")
    assert "聞き返さず" not in provider.prompts[-1]
