from __future__ import annotations

from pathlib import Path

from jdmc_customer_agent.improvement.harness import ImprovementHarness, compare_regressions


def _row(case_id: str, passed: bool, efficient: bool = True) -> dict[str, object]:
    return {"case_id": case_id, "passed": passed, "process": {"efficient": efficient}}


def test_new_failure_rejects_candidate() -> None:
    accepted, reason = compare_regressions(
        [_row("a", True), _row("b", False)],
        [_row("a", False), _row("b", True)],
    )
    assert not accepted
    assert "new failures" in reason


def test_pass_increase_accepts_candidate() -> None:
    accepted, _ = compare_regressions(
        [_row("a", True), _row("b", False)],
        [_row("a", True), _row("b", True)],
    )
    assert accepted


def test_same_pass_efficiency_regression_rejects() -> None:
    accepted, _ = compare_regressions([_row("a", True, True)], [_row("a", True, False)])
    assert not accepted


def test_candidate_generation_does_not_change_python(
    tmp_path: Path, fake_provider_factory: object
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("original\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("test\n", encoding="utf-8")
    (tmp_path / "agent" / "prompts").mkdir(parents=True)
    (tmp_path / "agent" / "prompts" / "system.md").write_text("old\n", encoding="utf-8")
    provider = fake_provider_factory(["new prompt"])  # type: ignore[operator]
    candidate = ImprovementHarness(tmp_path, provider, "model").create_candidate([])
    assert (tmp_path / "src" / "app.py").read_text(encoding="utf-8") == "original\n"
    assert (candidate / "agent" / "prompts" / "system.md").read_text(
        encoding="utf-8"
    ) == "new prompt\n"


def test_regression_callback_receives_candidate_and_decides(
    tmp_path: Path, fake_provider_factory: object
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    candidate = tmp_path / "improvement" / "candidates" / "candidate-x"
    candidate.mkdir(parents=True)
    baseline = [_row(str(index), index < 99) for index in range(100)]
    improved = [_row(str(index), True) for index in range(100)]
    provider = fake_provider_factory([])  # type: ignore[operator]
    decision = ImprovementHarness(tmp_path, provider, "model").regress_and_decide(
        candidate, baseline, lambda path: improved
    )
    assert decision["accepted"] is True
