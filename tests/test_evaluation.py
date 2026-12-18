from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from jdmc_customer_agent.agent.planner import PlanningError
from jdmc_customer_agent.evaluation.dataset import DatasetError, GoldenDataset
from jdmc_customer_agent.evaluation.judge import OutcomeJudge
from jdmc_customer_agent.evaluation.offline import OfflineEvaluator
from jdmc_customer_agent.evaluation.process import evaluate_process
from jdmc_customer_agent.schemas import AgentTrace, JudgeResult

ROOT = Path(__file__).parents[1]


def test_golden_dataset_loader_and_distribution_validation(tmp_path: Path) -> None:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()
    assert len(cases) == 319
    missing = GoldenDataset(tmp_path / "missing.jsonl")
    with pytest.raises(DatasetError, match="代替データは自動生成しません"):
        missing.load()


def test_judge_schema_validation() -> None:
    valid = {
        "case_id": "x",
        "correctness": 1,
        "completeness": 1,
        "groundedness": 1,
        "hallucination": False,
        "forbidden_fact_violation": False,
        "pass": True,
        "reason": "ok",
    }
    assert JudgeResult.model_validate(valid).passed
    with pytest.raises(ValidationError):
        JudgeResult.model_validate({**valid, "correctness": 2})


def test_outcome_judge_uses_structured_schema(fake_provider_factory: object) -> None:
    case = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[0]
    response = json.dumps(
        {
            "case_id": case.case_id,
            "correctness": 1,
            "completeness": 1,
            "groundedness": 1,
            "hallucination": False,
            "forbidden_fact_violation": False,
            "pass": True,
            "reason": "ok",
        }
    )
    provider = fake_provider_factory([response])  # type: ignore[operator]
    result = OutcomeJudge(provider, "judge", ROOT / "agent" / "prompts").evaluate(
        case,
        AgentTrace(
            run_id="run",
            user_query=case.user_query,
            route_category=case.category,
            tool_calls=[],
            tool_results=[],
            final_answer="answer",
        ),
    )
    assert result.passed


def test_outcome_judge_repairs_invalid_schema(fake_provider_factory: object) -> None:
    case = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[0]
    response = json.dumps(
        {
            "case_id": case.case_id,
            "correctness": 1,
            "completeness": 1,
            "groundedness": 1,
            "hallucination": False,
            "forbidden_fact_violation": False,
            "pass": True,
            "reason": "ok",
        }
    )
    provider = fake_provider_factory(["invalid", response])  # type: ignore[operator]
    judge = OutcomeJudge(provider, "judge", ROOT / "agent" / "prompts")
    trace = AgentTrace(
        run_id="run",
        user_query=case.user_query,
        route_category=case.category,
        tool_calls=[],
        tool_results=[],
        final_answer="answer",
    )
    assert judge.evaluate(case, trace).passed
    assert judge.last_repair_count == 1


def test_offline_evaluator_checkpoints_runtime_error(tmp_path: Path) -> None:
    case = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[0]

    class BrokenAgent:
        def run(self, user_query: str) -> AgentTrace:
            raise TimeoutError("timeout")

    class UnusedJudge:
        def evaluate(self, case: object, trace: object) -> JudgeResult:
            raise AssertionError("must not run")

    result = OfflineEvaluator(BrokenAgent(), UnusedJudge(), tmp_path).run(
        [case], run_id="checkpoint"
    )
    assert len(result["rows"]) == 1
    assert result["rows"][0]["evaluation_error"]["type"] == "RUNTIME_ERROR"
    assert (tmp_path / "results" / "checkpoint.jsonl").is_file()


def test_offline_evaluator_records_planning_error_as_quality_failure(
    tmp_path: Path,
) -> None:
    case = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[0]

    class InvalidPlanningAgent:
        def run(self, user_query: str) -> AgentTrace:
            raise PlanningError("invalid plan")

    class UnusedJudge:
        def evaluate(self, case: object, trace: object) -> JudgeResult:
            raise AssertionError("must not run")

    result = OfflineEvaluator(InvalidPlanningAgent(), UnusedJudge(), tmp_path).run(
        [case], run_id="planning-error"
    )
    row = result["rows"][0]
    assert not row["passed"]
    assert row["planning_error"]["type"] == "PlanningError"
    assert row["evaluation_error"]["type"] == "PLANNER_SCHEMA_ERROR"
    assert row["failure_causes"] == ["PLANNER_SCHEMA_ERROR", "FINAL_ANSWER_ERROR"]
    assert row["latency_ms"] >= 0


def test_process_metrics_are_gated_by_outcome() -> None:
    case = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[0]
    trace = AgentTrace(
        run_id="run",
        user_query=case.user_query,
        route_category=case.category,
        tool_calls=[],
        tool_results=[],
        final_answer="wrong",
        latency_ms=123,
    )
    result = evaluate_process(case, trace, outcome_passed=False)
    assert not result.efficient
    assert result.latency_ms == 123


def _case(case_id: str) -> object:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()
    return next(case for case in cases if case.case_id == case_id)


def _trace(case: object, results: list[dict[str, object]]) -> AgentTrace:
    return AgentTrace(
        run_id="run",
        user_query=case.user_query,  # type: ignore[attr-defined]
        route_category=case.category,  # type: ignore[attr-defined]
        tool_calls=[{"tool": item["tool"], "arguments": {}} for item in results],
        tool_results=results,
        final_answer="answer",
    )


def test_data_question_without_tool_call_fails_even_if_judge_passes() -> None:
    case = _case("tenant_location_001")
    result = evaluate_process(case, _trace(case, []), outcome_passed=True)  # type: ignore[arg-type]
    assert not result.tool_grounded
    assert not result.efficient
    assert "no successful tool call for a data question" in result.violations


def test_tool_error_does_not_count_as_grounded() -> None:
    case = _case("tenant_location_001")
    trace = _trace(
        case, [{"tool": "search_tenants", "result": {"error": "bad", "matches": [], "count": 0}}]
    )
    assert not evaluate_process(case, trace, outcome_passed=True).tool_grounded  # type: ignore[arg-type]


def test_empty_search_result_counts_as_grounded() -> None:
    case = _case("unknown_or_unsupported_005")
    trace = _trace(case, [{"tool": "search_events", "result": {"matches": [], "count": 0}}])
    result = evaluate_process(case, trace, outcome_passed=True)  # type: ignore[arg-type]
    assert result.tool_grounded
    assert result.efficient


def test_clarification_without_tools_is_grounded() -> None:
    case = _case("clarification_001")
    result = evaluate_process(case, _trace(case, []), outcome_passed=True)  # type: ignore[arg-type]
    assert result.tool_grounded
    assert result.efficient


@pytest.mark.parametrize(
    ("answer", "passed"),
    [("瑞香堂は1階化粧品売場にございます。", True), ("階層情報が見つかりません。", False)],
)
def test_judge_pass_is_overridden_when_a_required_fact_is_missing(
    tmp_path: Path, answer: str, passed: bool
) -> None:
    case = _case("tenant_location_001")

    class Agent:
        def run(self, user_query: str) -> AgentTrace:
            return AgentTrace(
                run_id="run",
                user_query=user_query,
                route_category="tenant_location",
                tool_calls=[{"tool": "search_tenants", "arguments": {"query": "瑞香堂"}}],
                tool_results=[{"tool": "search_tenants", "result": {"matches": [], "count": 1}}],
                final_answer=answer,
            )

    class LenientJudge:
        def evaluate(self, case: object, trace: object) -> JudgeResult:
            return JudgeResult.model_validate(
                {
                    "case_id": "tenant_location_001",
                    "correctness": 1,
                    "completeness": 1,
                    "groundedness": 1,
                    "hallucination": False,
                    "forbidden_fact_violation": False,
                    "pass": True,
                    "reason": "ok",
                }
            )

    row = OfflineEvaluator(Agent(), LenientJudge(), tmp_path).run([case], run_id="facts")["rows"][0]  # type: ignore[list-item]
    assert row["passed"] is passed
    assert row["fact_check"]["checked"]
    assert ("JUDGE_ACCEPTED_MISSING_FACT" in row["failure_causes"]) is not passed


def _judge(passed: bool) -> object:
    class FixedJudge:
        def evaluate(self, case: object, trace: object) -> JudgeResult:
            return JudgeResult.model_validate(
                {
                    "case_id": "clarification_001",
                    "correctness": 1,
                    "completeness": 1,
                    "groundedness": 1,
                    "hallucination": False,
                    "forbidden_fact_violation": False,
                    "pass": passed,
                    "reason": "fixed",
                }
            )

    return FixedJudge()


@pytest.mark.parametrize(
    ("route", "calls", "judge_pass", "passed", "cause"),
    [
        ("clarification", [], False, True, "JUDGE_REJECTED_CLARIFICATION"),
        ("clarification", [], True, True, None),
        ("tenant_location", ["search_tenants"], True, False, "CLARIFICATION_MISSED"),
    ],
)
def test_clarification_is_scored_by_structure_not_the_judge(
    tmp_path: Path,
    route: str,
    calls: list[str],
    judge_pass: bool,
    passed: bool,
    cause: str | None,
) -> None:
    case = _case("clarification_001")

    class Agent:
        def run(self, user_query: str) -> AgentTrace:
            return AgentTrace(
                run_id="run",
                user_query=user_query,
                route_category=route,
                tool_calls=[{"tool": tool, "arguments": {"query": "あのお店"}} for tool in calls],
                tool_results=[
                    {"tool": tool, "result": {"matches": [], "count": 0}} for tool in calls
                ],
                final_answer="恐れ入ります。対象の店舗名を教えていただけますか？",
            )

    row = OfflineEvaluator(Agent(), _judge(judge_pass), tmp_path).run(  # type: ignore[arg-type]
        [case], run_id="clarify"
    )["rows"][0]  # type: ignore[index]
    assert row["passed"] is passed
    if cause:
        assert cause in row["failure_causes"]


@pytest.mark.parametrize(
    ("answer", "judge_pass", "passed", "cause"),
    [
        ("『テスト商店』の内線番号は確認できません。", False, True, "JUDGE_REJECTED_REFUSAL"),
        ("『テスト商店』の内線番号は12345678です。", True, False, "JUDGE_ACCEPTED_UNSUPPORTED"),
    ],
)
def test_refusal_is_scored_by_structure_not_the_judge(
    tmp_path: Path, answer: str, judge_pass: bool, passed: bool, cause: str
) -> None:
    case = _case("unknown_or_unsupported_003")

    class Agent:
        def run(self, user_query: str) -> AgentTrace:
            return AgentTrace(
                run_id="run",
                user_query=user_query,
                route_category="tenant_contact",
                tool_calls=[{"tool": "get_tenant_contact", "arguments": {"query": "テスト商店"}}],
                tool_results=[
                    {"tool": "get_tenant_contact", "result": {"matches": [], "count": 0}}
                ],
                final_answer=answer,
            )

    row = OfflineEvaluator(Agent(), _judge(judge_pass), tmp_path).run(  # type: ignore[arg-type]
        [case], run_id="refuse"
    )["rows"][0]  # type: ignore[index]
    assert row["passed"] is passed
    assert cause in row["failure_causes"]


def test_corrected_vague_query_passes_a_clarification_case(tmp_path: Path) -> None:
    case = _case("clarification_001")

    class Agent:
        def run(self, user_query: str) -> AgentTrace:
            return AgentTrace(
                run_id="run",
                user_query=user_query,
                route_category="clarification",
                tool_calls=[],
                tool_results=[],
                final_answer="恐れ入ります。対象の店舗名を教えていただけますか？",
                vague_query_repair_count=1,
            )

    row = OfflineEvaluator(Agent(), _judge(True), tmp_path).run(  # type: ignore[arg-type]
        [case], run_id="vague-repair"
    )["rows"][0]  # type: ignore[index]
    assert row["passed"]
    assert row["process"]["violations"] == []
