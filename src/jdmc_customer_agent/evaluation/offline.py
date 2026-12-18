from __future__ import annotations

import json
import shutil
import time
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from jdmc_customer_agent.agent.planner import PlanningError
from jdmc_customer_agent.evaluation.facts import FactChecker, refusal_check
from jdmc_customer_agent.evaluation.process import evaluate_process
from jdmc_customer_agent.schemas import AgentTrace, GoldenCase, JudgeResult


class AgentRunner(Protocol):
    def run(self, user_query: str) -> AgentTrace: ...


class Judge(Protocol):
    def evaluate(self, case: GoldenCase, trace: AgentTrace) -> JudgeResult: ...


class OfflineEvaluator:
    def __init__(
        self,
        agent: AgentRunner,
        judge: Judge,
        eval_dir: Path,
        fact_checker: FactChecker | None = None,
    ) -> None:
        self.agent = agent
        self.judge = judge
        self.eval_dir = eval_dir
        self.fact_checker = fact_checker or FactChecker()

    def run(self, cases: list[GoldenCase], run_id: str | None = None) -> dict[str, Any]:
        identifier = (
            run_id or f"offline-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        )
        results_dir = self.eval_dir / "results"
        reports_dir = self.eval_dir / "reports"
        results_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)
        result_path = results_dir / f"{identifier}.jsonl"
        report_path = reports_dir / f"{identifier}.md"
        rows: list[dict[str, Any]] = []
        for case in cases:
            started = time.perf_counter()
            try:
                trace = self.agent.run(case.user_query)
            except PlanningError as exc:
                rows.append(
                    self._error_row(
                        case,
                        "PLANNER_SCHEMA_ERROR",
                        exc,
                        round((time.perf_counter() - started) * 1000, 3),
                    )
                )
                self._checkpoint(result_path, report_path, identifier, rows)
                continue
            except Exception as exc:
                rows.append(
                    self._error_row(
                        case,
                        "RUNTIME_ERROR",
                        exc,
                        round((time.perf_counter() - started) * 1000, 3),
                    )
                )
                self._checkpoint(result_path, report_path, identifier, rows)
                continue
            facts = self.fact_checker.check(case, trace.final_answer)
            clarified = self._clarification_check(case, trace)
            refused = refusal_check(case, trace.final_answer, trace.tool_results)
            structural = clarified if clarified is not None else refused
            try:
                outcome = self.judge.evaluate(case, trace)
                # 聞き返しと案内できない質問への断りは、Judgeでなく構造で判定する
                # （聞き返し: 聞き返しを選び検索しない。断り: 断っていて根拠のない値を言わない）
                outcome_passed = outcome.passed if structural is None else structural
                process = evaluate_process(case, trace, outcome_passed)
                row = {
                    "case_id": case.case_id,
                    "category": case.category,
                    "difficulty": case.difficulty,
                    "passed": outcome_passed and process.efficient and facts.passed,
                    "outcome": outcome.model_dump(mode="json", by_alias=True),
                    "process": process.model_dump(mode="json"),
                    "trace": trace.model_dump(mode="json"),
                    "judge_repair_count": int(
                        getattr(self.judge, "last_repair_count", 0)
                    ),
                    "evaluation_error": None,
                    "planning_error": None,
                    "fact_check": facts.to_dict(),
                    "clarification_check": clarified,
                    "refusal_check": refused,
                }
            except Exception as exc:
                process = evaluate_process(case, trace, bool(structural))
                row = {
                    "case_id": case.case_id,
                    "category": case.category,
                    "difficulty": case.difficulty,
                    "passed": bool(structural) and process.efficient,
                    "outcome": None,
                    "process": process.model_dump(mode="json"),
                    "trace": trace.model_dump(mode="json"),
                    "judge_repair_count": int(
                        getattr(self.judge, "last_repair_count", 0)
                    ),
                    "evaluation_error": {
                        "type": "JUDGE_PARSE_ERROR",
                        "exception": type(exc).__name__,
                        "message": str(exc),
                    },
                    "planning_error": None,
                    "fact_check": facts.to_dict(),
                    "clarification_check": clarified,
                    "refusal_check": refused,
                }
            row.update(self._observable_fields(trace))
            row["failure_causes"] = self._failure_causes(case, row)
            rows.append(row)
            self._checkpoint(result_path, report_path, identifier, rows)
        shutil.copyfile(report_path, reports_dir / "offline_latest.md")
        return {
            "run_id": identifier,
            "rows": rows,
            "result_path": result_path,
            "report_path": report_path,
        }

    @staticmethod
    def _checkpoint(
        result_path: Path,
        report_path: Path,
        run_id: str,
        rows: list[dict[str, Any]],
    ) -> None:
        result_path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        report_path.write_text(OfflineEvaluator._report(run_id, rows), encoding="utf-8")

    @staticmethod
    def _error_row(
        case: GoldenCase, error_type: str, exc: Exception, latency_ms: float
    ) -> dict[str, Any]:
        planning_error = (
            {"type": type(exc).__name__, "message": str(exc)}
            if error_type == "PLANNER_SCHEMA_ERROR"
            else None
        )
        return {
            "case_id": case.case_id,
            "category": case.category,
            "difficulty": case.difficulty,
            "passed": False,
            "outcome": None,
            "process": {
                "case_id": case.case_id,
                "outcome_gate_passed": False,
                "efficient": False,
                "tool_call_count": 0,
                "retrieval_count": 0,
                "duplicate_tool_call_count": 0,
                "invalid_tool_call_count": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_ms": latency_ms,
                "violations": [error_type],
                "tool_grounded": False,
            },
            "trace": None,
            "route_category": None,
            "planning_error": planning_error,
            "tool_calls": [],
            "invalid_tool_calls": 0,
            "final_answer": None,
            "latency_ms": latency_ms,
            "judge_repair_count": 0,
            "evaluation_error": {
                "type": error_type,
                "exception": type(exc).__name__,
                "message": str(exc),
            },
            "failure_causes": [error_type, "FINAL_ANSWER_ERROR"],
        }

    @staticmethod
    def _clarification_check(case: GoldenCase, trace: AgentTrace) -> bool | None:
        """聞き返しケースだけ判定する。聞き返しRouteなら定型の確認文が返る。"""
        if case.category != "clarification":
            return None
        return trace.route_category == "clarification" and not trace.tool_calls

    @staticmethod
    def _observable_fields(trace: AgentTrace) -> dict[str, Any]:
        return {
            "route_category": trace.route_category,
            "tool_calls": [call.model_dump(mode="json") for call in trace.tool_calls],
            "invalid_tool_calls": trace.invalid_tool_call_count,
            "final_answer": trace.final_answer,
            "latency_ms": trace.latency_ms,
        }

    @staticmethod
    def _failure_causes(case: GoldenCase, row: dict[str, Any]) -> list[str]:
        trace_data = row.get("trace") or {}
        outcome = row.get("outcome") or {}
        process = row["process"]
        actual_tools = {call["tool"] for call in trace_data.get("tool_calls", [])}
        causes = []
        if trace_data.get("route_category") != case.category:
            causes.append("PLANNER_ROUTE_ERROR")
        if actual_tools != set(case.expected_tools):
            causes.append("TOOL_SELECTION_ERROR")
        if int(trace_data.get("invalid_tool_call_count", 0)):
            causes.append("TOOL_ARGUMENT_ERROR")
        if not bool(row["passed"]):
            causes.append("FINAL_ANSWER_ERROR")
        if bool(outcome.get("hallucination")):
            causes.append("HALLUCINATION")
        if bool(outcome.get("forbidden_fact_violation")):
            causes.append("FORBIDDEN_FACT_VIOLATION")
        if bool(outcome.get("pass")) and any(
            float(outcome.get(field, 0)) < 1
            for field in ("correctness", "completeness", "groundedness")
        ):
            causes.append("JUDGE_SUSPECT")
        if process["violations"] and bool(outcome.get("pass")):
            causes.append("PROCESS_INEFFICIENT")
        if row.get("evaluation_error"):
            causes.append("JUDGE_PARSE_ERROR")
        if case.expected_tools and not process.get("tool_grounded", True):
            causes.append("UNGROUNDED_ANSWER")
            if bool(outcome.get("pass")):
                causes.append("JUDGE_ACCEPTED_UNGROUNDED")
        clarified = row.get("clarification_check")
        if clarified is False:
            causes.append("CLARIFICATION_MISSED")
        if clarified is True and not bool(outcome.get("pass")):
            causes.append("JUDGE_REJECTED_CLARIFICATION")
        refused = row.get("refusal_check")
        if refused is False:
            causes.append("REFUSAL_MISSED")
        if refused is True and not bool(outcome.get("pass")):
            causes.append("JUDGE_REJECTED_REFUSAL")
        if refused is False and bool(outcome.get("pass")):
            causes.append("JUDGE_ACCEPTED_UNSUPPORTED")
        fact_check = row.get("fact_check") or {}
        if fact_check.get("missing"):
            causes.append("REQUIRED_FACT_MISSING")
            if bool(outcome.get("pass")):
                causes.append("JUDGE_ACCEPTED_MISSING_FACT")
        return causes

    @staticmethod
    def _report(run_id: str, rows: list[dict[str, Any]]) -> str:
        total = len(rows)
        passed = sum(bool(row["passed"]) for row in rows)
        categories: dict[str, list[bool]] = defaultdict(list)
        difficulties: dict[str, list[bool]] = defaultdict(list)
        for row in rows:
            categories[str(row["category"])].append(bool(row["passed"]))
            difficulties[str(row["difficulty"])].append(bool(row["passed"]))
        efficient = sum(bool(row["process"]["efficient"]) for row in rows)
        failed = [str(row["case_id"]) for row in rows if not row["passed"]]
        lines = [
            f"# Offline Evaluation: {run_id}",
            "",
            f"- Total cases: {total}",
            f"- Pass: {passed}",
            f"- Fail: {total - passed}",
            f"- Pass rate: {(passed / total if total else 0):.1%}",
            f"- Tool efficiency: {(efficient / total if total else 0):.1%}",
            "",
            "## Category pass rate",
            "",
        ]
        lines += [
            f"- {name}: {sum(values)}/{len(values)} ({sum(values) / len(values):.1%})"
            for name, values in sorted(categories.items())
        ]
        lines += ["", "## Difficulty pass rate", ""]
        lines += [
            f"- {name}: {sum(values)}/{len(values)} ({sum(values) / len(values):.1%})"
            for name, values in sorted(difficulties.items())
        ]
        lines += ["", "## Failed case IDs", "", *(f"- {case_id}" for case_id in failed)]
        if not failed:
            lines.append("- None")
        return "\n".join(lines) + "\n"
