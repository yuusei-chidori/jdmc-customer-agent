from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from jdmc_customer_agent.providers.base import LLMProvider

ALLOWED_PATHS = (
    "agent/prompts",
    "agent/config/routing.yaml",
    "agent/config/retrieval.yaml",
    "agent/config/tool_descriptions.yaml",
    "agent/config/few_shot.json",
    "eval/datasets",
)


def compare_regressions(
    baseline: list[dict[str, Any]], candidate: list[dict[str, Any]]
) -> tuple[bool, str]:
    baseline_by_id = {row["case_id"]: row for row in baseline}
    candidate_by_id = {row["case_id"]: row for row in candidate}
    if baseline_by_id.keys() != candidate_by_id.keys():
        return False, "case set changed"
    new_failures = [
        case_id
        for case_id, before in baseline_by_id.items()
        if before["passed"] and not candidate_by_id[case_id]["passed"]
    ]
    if new_failures:
        return False, f"new failures: {', '.join(sorted(new_failures))}"
    baseline_pass = sum(bool(row["passed"]) for row in baseline)
    candidate_pass = sum(bool(row["passed"]) for row in candidate)
    if candidate_pass < baseline_pass:
        return False, "total pass decreased"
    if candidate_pass > baseline_pass:
        return True, "total pass increased"
    baseline_efficiency = sum(bool(row["process"]["efficient"]) for row in baseline)
    candidate_efficiency = sum(bool(row["process"]["efficient"]) for row in candidate)
    if candidate_efficiency > baseline_efficiency:
        return True, "process efficiency improved"
    return False, "no improvement"


def _python_tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted((root / "src").rglob("*.py")) + sorted((root / "tests").rglob("*.py")):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


class ImprovementHarness:
    def __init__(self, root: Path, provider: LLMProvider, model: str) -> None:
        self.root = root
        self.provider = provider
        self.model = model

    def create_candidate(self, baseline_rows: list[dict[str, Any]]) -> Path:
        before_digest = _python_tree_digest(self.root)
        run_id = f"candidate-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        candidate = self.root / "improvement" / "candidates" / run_id
        for relative in ALLOWED_PATHS:
            source = self.root / relative
            destination = candidate / relative
            if source.is_dir():
                shutil.copytree(source, destination, ignore=shutil.ignore_patterns("candidates"))
            elif source.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        failures = [row for row in baseline_rows if not row["passed"]]
        prompt = (
            "JDMC百貨店受付Agentの失敗分析を基にsystem promptの改善案本文だけを返してください。"
            "事実を追加せず、簡潔・丁寧・検索結果限定・曖昧時聞き返しを維持してください。"
            f"\n現在: {(self.root / 'agent/prompts/system.md').read_text(encoding='utf-8')}"
            f"\n失敗: {json.dumps(failures, ensure_ascii=False)[:12000]}"
        )
        proposed, _ = self.provider.generate(model=self.model, prompt=prompt)
        system_path = candidate / "agent" / "prompts" / "system.md"
        system_path.parent.mkdir(parents=True, exist_ok=True)
        system_path.write_text(proposed.strip() + "\n", encoding="utf-8")
        if _python_tree_digest(self.root) != before_digest:
            raise RuntimeError("Improvement HarnessがPython codeを変更しました")
        return candidate

    def regress_and_decide(
        self,
        candidate: Path,
        baseline_rows: list[dict[str, Any]],
        run_full_regression: Callable[[Path], list[dict[str, Any]]],
    ) -> dict[str, Any]:
        before_digest = _python_tree_digest(self.root)
        candidate_rows = run_full_regression(candidate)
        accepted, reason = compare_regressions(baseline_rows, candidate_rows)
        decision = {"candidate": str(candidate), "accepted": accepted, "reason": reason}
        (candidate / "decision.json").write_text(
            json.dumps(decision, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        history = self.root / "improvement" / "history" / f"{candidate.name}.json"
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_text(
            json.dumps(decision, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if _python_tree_digest(self.root) != before_digest:
            raise RuntimeError("Regression中にPython codeが変更されました")
        return decision
