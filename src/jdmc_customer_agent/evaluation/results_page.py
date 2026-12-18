"""Golden の質問と各モデルの回答を並べて読める、単一ファイルのHTMLを作る。

各モデルの最新の正式Baselineと、その1つ前のBaselineを比べる。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jdmc_customer_agent.schemas import GoldenCase

TEMPLATE = Path(__file__).with_name("results_page.html")
# 長い採点理由や検索結果はページを重くするため、先頭だけ残す
REASON_LIMIT = 700
RESULT_LIMIT = 500


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …"


def _rows(path: Path) -> dict[str, dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {row["case_id"]: row for row in map(json.loads, lines) if row}


def _latest_two(model_dir: Path) -> tuple[Path, Path] | None:
    versions = sorted(
        (path for path in model_dir.glob("baseline_v*") if (path / "results.jsonl").is_file()),
        key=lambda path: int(re.sub(r"\D", "", path.name) or 0),
    )
    return (versions[-2], versions[-1]) if len(versions) >= 2 else None


def _answer(row: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    trace = row.get("trace") or {}
    outcome = row.get("outcome") or {}
    return {
        "p": bool(row["passed"]),
        "pp": bool(previous and previous["passed"]),
        "route": row.get("route_category"),
        "calls": [
            f"{call['tool']}({', '.join(f'{k}={v}' for k, v in call['arguments'].items())})"
            for call in row.get("tool_calls") or []
        ],
        "answer": row.get("final_answer") or "",
        "causes": [cause for cause in row.get("failure_causes") or [] if cause != "JUDGE_SUSPECT"],
        "reason": _clip(outcome.get("reason") or "", REASON_LIMIT),
        "missing": (row.get("fact_check") or {}).get("missing") or [],
        "results": [
            _clip(item.get("result"), RESULT_LIMIT) for item in trace.get("tool_results") or []
        ],
    }


def build_results_page(baselines_dir: Path, cases: list[GoldenCase], output: Path) -> Path:
    models: list[dict[str, Any]] = []
    answers: dict[str, list[dict[str, Any]]] = {case.case_id: [] for case in cases}
    for model_dir in sorted(path for path in baselines_dir.iterdir() if path.is_dir()):
        pair = _latest_two(model_dir)
        if pair is None:
            continue
        previous_dir, current_dir = pair
        current = _rows(current_dir / "results.jsonl")
        previous = _rows(previous_dir / "results.jsonl")
        manifest = json.loads((current_dir / "manifest.json").read_text(encoding="utf-8"))
        models.append(
            {
                "name": manifest.get("agent_model") or model_dir.name,
                "version": manifest.get("harness_version") or "",
                "commit": (manifest.get("git_commit") or "")[:7],
                "baseline": f"{current_dir.name}（前回 {previous_dir.name}）",
                "pass": sum(bool(row["passed"]) for row in current.values()),
                "prev": sum(bool(row["passed"]) for row in previous.values()),
            }
        )
        for case_id in answers:
            answers[case_id].append(_answer(current[case_id], previous.get(case_id)))
    order = sorted(range(len(models)), key=lambda index: -int(models[index]["pass"]))
    data = {
        "models": [models[index] for index in order],
        "cases": [
            {
                "id": case.case_id,
                "cat": case.category,
                "diff": case.difficulty,
                "q": case.user_query,
                "facts": case.expected_answer_facts,
                "forbidden": case.forbidden_facts,
                "tools": case.expected_tools,
                "max": case.process_expectation.max_tool_calls,
                "r": [answers[case.case_id][index] for index in order],
            }
            for case in cases
        ],
    }
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", payload), "utf-8")
    return output
