from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from jdmc_customer_agent.evaluation.dataset import GoldenDataset
from jdmc_customer_agent.improvement.loop import (
    GoldenSplit,
    ImprovementLoop,
    Proposal,
    failure_summary,
    judge_holdout,
    judge_working,
    load_split,
    split_golden,
    validate_candidate,
)

ROOT = Path(__file__).parents[1]
CASES = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()


def _row(case_id: str, passed: bool) -> dict[str, Any]:
    return {"case_id": case_id, "passed": passed, "failure_causes": [], "trace": {}}


def _workspace(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "agent", tmp_path / "agent")
    for name in ("src", "tests"):
        (tmp_path / name).mkdir()
    return tmp_path


def test_split_is_deterministic_disjoint_and_stratified() -> None:
    first, second = split_golden(CASES), split_golden(CASES)
    assert first == second
    assert not set(first.working) & set(first.holdout)
    assert len(first.working) + len(first.holdout) == len(CASES)
    counts = Counter(case.category for case in CASES)
    categories = {category for category, count in counts.items() if count > 1}
    by_id = {case.case_id: case.category for case in CASES}
    assert {by_id[case_id] for case_id in first.holdout} == categories


def test_committed_split_matches_the_generator() -> None:
    committed = load_split(ROOT / "eval" / "datasets" / "splits" / "golden_v001.json")
    assert committed == split_golden(CASES)


def test_failure_summary_hides_expected_facts() -> None:
    cases = {case.case_id: case for case in CASES}
    case = cases["tenant_location_001"]
    rows = [_row("tenant_location_001", False), _row("tenant_location_002", True)]
    summary = failure_summary(rows, cases)
    assert [item["case_id"] for item in summary] == ["tenant_location_001"]
    assert case.expected_answer_facts[0] not in json.dumps(summary, ensure_ascii=False)


def test_validation_rejects_new_knowledge_base_names(tmp_path: Path) -> None:
    base = _workspace(tmp_path / "base")
    candidate = _workspace(tmp_path / "candidate")
    planner = candidate / "agent" / "prompts" / "planner.md"
    planner.write_text(planner.read_text(encoding="utf-8") + "- 例: 瑞香堂\n", encoding="utf-8")
    problems = validate_candidate(candidate, base, ["瑞香堂", "JDMC百貨店"], [])
    assert any("瑞香堂" in problem for problem in problems)
    assert not any("JDMC百貨店" in problem for problem in problems)


def test_validation_rejects_copied_holdout_questions(tmp_path: Path) -> None:
    base = _workspace(tmp_path / "base")
    candidate = _workspace(tmp_path / "candidate")
    question = "テスト用のとても長い質問文ですか？"
    system = candidate / "agent" / "prompts" / "system.md"
    system.write_text(system.read_text(encoding="utf-8") + question + "\n", encoding="utf-8")
    assert validate_candidate(candidate, base, [], [question])


def test_validation_rejects_broken_tool_descriptions(tmp_path: Path) -> None:
    base = _workspace(tmp_path / "base")
    candidate = _workspace(tmp_path / "candidate")
    tools = candidate / "agent" / "config" / "tool_descriptions.yaml"
    tools.write_text(
        tools.read_text(encoding="utf-8").replace("    floor:", "    tenant_floor:"),
        encoding="utf-8",
    )
    assert any("設定を読み込めません" in p for p in validate_candidate(candidate, base, [], []))


def test_working_set_needs_a_net_gain_with_at_most_one_new_failure() -> None:
    base = [_row("a", True), _row("b", True), _row("c", False), _row("d", False)]
    assert judge_working(base, [_row("a", True), _row("b", True), _row("c", True)]).accepted
    swap = [_row("a", False), _row("b", True), _row("c", True), _row("d", True)]
    assert judge_working(base, swap).accepted
    two_lost = [_row("a", False), _row("b", False), _row("c", True), _row("d", True)]
    assert not judge_working(base, two_lost).accepted
    assert not judge_working(base, base).accepted


def test_holdout_must_not_get_worse() -> None:
    base = [_row("x", True), _row("y", False)]
    assert judge_holdout(base, [_row("x", True), _row("y", False)]).accepted
    assert not judge_holdout(base, [_row("x", False), _row("y", False)]).accepted


class _Proposer:
    def __init__(self, proposals: list[Proposal]) -> None:
        self.proposals = proposals
        self.calls = 0
        self.focuses: list[str | None] = []

    def propose(
        self, files: dict[str, str], failures: Any, tried: list[str], focus: Any = None
    ) -> Proposal:
        self.calls += 1
        self.focuses.append(focus["case_id"] if focus else None)
        return self.proposals.pop(0)


def _loop(tmp_path: Path, proposals: list[Proposal], improved_marker: str) -> ImprovementLoop:
    root = _workspace(tmp_path / "root")
    split = GoldenSplit(working=["w1", "w2", "w3"], holdout=["h1"])
    cases = {case.case_id: case for case in CASES[:4]}
    cases = dict(zip(["w1", "w2", "w3", "h1"], cases.values(), strict=True))

    def evaluate(candidate: Path, case_ids: list[str]) -> list[dict[str, Any]]:
        system = (candidate / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
        improved = improved_marker in system
        return [_row(case_id, case_id in ("w1", "h1") or improved) for case_id in case_ids]

    return ImprovementLoop(
        root, _Proposer(proposals), evaluate, split, cases, [], run_dir=tmp_path / "run"
    )


def test_loop_accepts_an_improving_candidate_without_touching_agent(tmp_path: Path) -> None:
    original = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    proposal = Proposal("agent/prompts/system.md", original + "改善\n", "test")
    loop = _loop(tmp_path, [proposal], improved_marker="改善")
    result = loop.run(rounds=1, candidates_per_round=2)
    assert len(result.accepted) == 1
    assert result.attempts[0].working == (1, 3)
    root_system = tmp_path / "root" / "agent" / "prompts" / "system.md"
    assert root_system.read_text(encoding="utf-8") == original
    report = (tmp_path / "run" / "report.md").read_text(encoding="utf-8")
    assert "採用" in report


def test_loop_rejects_and_records_tried_ideas(tmp_path: Path) -> None:
    original = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    proposals = [
        Proposal("agent/prompts/system.md", original + "変更A\n", "案A"),
        Proposal("agent/prompts/system.md", original + "変更B\n", "案B"),
    ]
    loop = _loop(tmp_path, proposals, improved_marker="存在しない")
    result = loop.run(rounds=1, candidates_per_round=2)
    assert not result.accepted
    assert [attempt.stage for attempt in result.attempts] == ["working", "working"]
    summary = json.loads((tmp_path / "run" / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["attempts"]) == 2


def test_each_candidate_targets_a_different_failure(tmp_path: Path) -> None:
    original = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    proposals = [
        Proposal("agent/prompts/system.md", original + "変更A\n", "案A"),
        Proposal("agent/prompts/system.md", original + "変更B\n", "案B"),
    ]
    loop = _loop(tmp_path, proposals, improved_marker="存在しない")
    result = loop.run(rounds=1, candidates_per_round=2)
    focuses = [attempt.focus for attempt in result.attempts]
    assert len(set(focuses)) == 2
