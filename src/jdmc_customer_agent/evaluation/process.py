from __future__ import annotations

from jdmc_customer_agent.schemas import AgentTrace, GoldenCase, ProcessEvaluation


def evaluate_process(
    case: GoldenCase, trace: AgentTrace, outcome_passed: bool
) -> ProcessEvaluation:
    tool_names = [call.tool for call in trace.tool_calls]
    expectation = case.process_expectation
    violations: list[str] = []
    if len(tool_names) > expectation.max_tool_calls:
        violations.append("max_tool_calls exceeded")
    if trace.duplicate_tool_call_count > expectation.max_duplicate_tool_calls:
        violations.append("max_duplicate_tool_calls exceeded")
    disallowed = sorted(set(tool_names) - set(expectation.allowed_tools))
    if disallowed:
        violations.append(f"disallowed tools: {', '.join(disallowed)}")
    if trace.invalid_tool_call_count:
        violations.append("invalid tool call detected")
    # データが必要な質問は、検索結果0件でもよいが、Toolが1回以上正常に実行されている必要がある
    tool_grounded = not case.expected_tools or any(
        isinstance(item.get("result"), dict) and not item["result"].get("error")
        for item in trace.tool_results
    )
    if not tool_grounded:
        violations.append("no successful tool call for a data question")
    retrieval_count = sum(
        int(item.get("result", {}).get("count", 0))
        for item in trace.tool_results
        if isinstance(item.get("result"), dict)
    )
    return ProcessEvaluation(
        case_id=case.case_id,
        outcome_gate_passed=outcome_passed,
        efficient=outcome_passed and not violations,
        tool_call_count=len(tool_names),
        retrieval_count=retrieval_count,
        duplicate_tool_call_count=trace.duplicate_tool_call_count,
        invalid_tool_call_count=trace.invalid_tool_call_count,
        input_tokens=trace.input_tokens,
        output_tokens=trace.output_tokens,
        latency_ms=trace.latency_ms,
        violations=violations,
        tool_grounded=tool_grounded,
    )
