from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from jdmc_customer_agent.evaluation import baselines
from jdmc_customer_agent.evaluation.baselines import (
    MODEL_ARTIFACT_CHANGED_DURING_RUN,
    MODEL_ARTIFACT_STABLE,
    BaselineManifest,
    ModelIdentity,
    ModelIdentitySidecar,
    artifact_identity_confidence,
    changed_variables,
    comparison_report,
    comparison_status,
    config_fingerprints,
    file_sha256,
    generate_run_id,
    get_git_commit,
    get_harness_version,
    next_baseline_version,
    normalize_model_id,
    save_baseline,
    summarize_rows,
    verify_model_identity_stability,
    write_identity_sidecar,
)


def _identity(
    model: str,
    digest: str,
    *,
    provenance: str = "runtime_captured",
    verified: bool = True,
) -> ModelIdentity:
    return ModelIdentity.model_validate(
        {
            "requested_model_id": model,
            "resolved_model_id": model,
            "digest": digest,
            "quantization": "Q4_K_M",
            "parameter_size": "2B",
            "size_bytes": 123,
            "parent_model": None,
            "captured_at": "2026-09-13T00:00:00Z",
            "provenance": provenance,
            "verified_against_run": verified,
        }
    )


def _identities(
    agent_digest: str = "a",
    judge_digest: str = "j",
    embedding_digest: str = "e",
) -> dict[str, ModelIdentity]:
    return {
        "agent": _identity("agent:latest", agent_digest),
        "judge": _identity("judge:latest", judge_digest),
        "embedding": _identity("embedding:latest", embedding_digest),
    }


def _manifest(**updates: object) -> BaselineManifest:
    values: dict[str, object] = {
        "run_id": "run-1",
        "harness_version": "harness-v0.1",
        "git_commit": "a" * 40,
        "agent_model": "qwen3:1.7b",
        "judge_model": "qwen3:1.7b",
        "embedding_model": "qwen3-embedding:0.6b",
        "dataset_version": "golden_v002",
        "system_prompt_sha256": "1" * 64,
        "routing_config_sha256": "2" * 64,
        "retrieval_config_sha256": "3" * 64,
        "tool_descriptions_sha256": "4" * 64,
        "few_shot_sha256": "5" * 64,
        "agent_current_date": "2026-09-12",
        "started_at": "2026-09-12T08:39:05",
        "completed_at": "2026-09-12T09:10:00",
        "case_count": 100,
        "outcome_pass": 22,
        "outcome_fail": 78,
        "runtime": {"python": "3.13", "ollama": True},
        "metrics": {
            "route_error": 74,
            "no_tool_call": 93,
            "valid_tool_call": 0,
            "judge_suspicious": 23,
            "avg_latency_ms": 11510.4,
        },
        "artifacts": {},
    }
    values.update(updates)
    return BaselineManifest.model_validate(values)


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        ("qwen3:1.7b", "qwen3-1.7b"),
        ("org/model name", "org-model-name"),
        (r"org\model:latest", "org-model-latest"),
    ],
)
def test_model_id_normalization(model_id: str, expected: str) -> None:
    assert normalize_model_id(model_id) == expected


def test_sha256_fingerprint_and_missing_config(tmp_path: Path) -> None:
    path = tmp_path / "value.txt"
    path.write_text("model evaluation\n", encoding="utf-8")
    assert file_sha256(path) == "86cea70c2426ec7fd52d36a4bd802ea3e0b5461c16d2796f8fa58b2c1183f7e0"
    assert file_sha256(tmp_path / "missing") is None
    assert set(config_fingerprints(tmp_path).values()) == {None}


def test_git_commit_and_harness_tag_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = "a" * 40

    def fake_git(root: Path, *arguments: str) -> str | None:
        if arguments == ("rev-parse", "HEAD"):
            return commit
        if arguments == ("tag", "--points-at", commit):
            return "other-tag\nharness-v9.9"
        return None

    monkeypatch.setattr(baselines, "_git", fake_git)
    commit = get_git_commit(tmp_path)
    assert commit is not None and len(commit) == 40
    assert get_harness_version(tmp_path, commit) == "harness-v9.9"


def test_git_metadata_falls_back_to_environment_without_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing_git(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError("git")

    monkeypatch.setattr(baselines.subprocess, "run", missing_git)
    monkeypatch.setenv("HARNESS_GIT_COMMIT", "b" * 40)
    monkeypatch.setenv("HARNESS_VERSION", "harness-v0.1")
    assert get_git_commit(tmp_path) == "b" * 40
    assert get_harness_version(tmp_path, "b" * 40) == "harness-v0.1"


def test_manifest_generation_round_trip() -> None:
    manifest = _manifest()
    loaded = BaselineManifest.model_validate_json(manifest.model_dump_json())
    assert loaded.case_count == 100
    assert loaded.agent_model == "qwen3:1.7b"


def test_save_rejects_overwrite_and_creates_new_version(tmp_path: Path) -> None:
    artifact = tmp_path / "source.jsonl"
    artifact.write_text("{}\n", encoding="utf-8")
    baselines = tmp_path / "baselines"
    first = save_baseline(
        baselines,
        _manifest(),
        {"results.jsonl": artifact, "smoke.jsonl": None},
        "baseline_v001",
    )
    stored = json.loads((first / "manifest.json").read_text())
    assert stored["artifacts"]["results.jsonl"] == "results.jsonl"
    assert stored["artifacts"]["smoke.jsonl"] is None
    with pytest.raises(FileExistsError, match="上書きできません"):
        save_baseline(baselines, _manifest(), {}, "baseline_v001")
    assert next_baseline_version(first.parent) == "baseline_v002"
    second = save_baseline(baselines, _manifest(run_id="run-2"), {})
    assert second.name == "baseline_v002"


def test_new_baseline_tracks_model_identity_sidecar(tmp_path: Path) -> None:
    identities = _identities()
    destination = save_baseline(
        tmp_path,
        _manifest(
            model_identities=identities,
            model_artifact_status=MODEL_ARTIFACT_STABLE,
        ),
        {},
        "baseline_v001",
    )
    stored = json.loads((destination / "manifest.json").read_text())
    assert stored["model_identities"]["agent"]["digest"] == "a"
    assert stored["artifacts"]["model_identity.json"] == "model_identity.json"
    sidecar = ModelIdentitySidecar.model_validate_json(
        (destination / "model_identity.json").read_text()
    )
    assert sidecar.artifact_status == MODEL_ARTIFACT_STABLE


def test_run_id_is_unique() -> None:
    moment = datetime(2026, 9, 12, tzinfo=UTC)
    first = generate_run_id("qwen3:1.7b", "golden_v002", moment)
    second = generate_run_id("qwen3:1.7b", "golden_v002", moment)
    assert first != second
    assert "qwen3-1.7b" in first


def test_one_model_comparison_report(tmp_path: Path) -> None:
    save_baseline(tmp_path, _manifest(), {}, "baseline_v001")
    report = comparison_report(tmp_path)
    assert "qwen3:1.7b" in report
    assert "COMPARABLE" in report
    assert "none (reference)" in report


def test_multiple_model_comparability_and_changed_variables(tmp_path: Path) -> None:
    reference = _manifest()
    comparable = _manifest(run_id="run-2", agent_model="qwen3:4b", outcome_pass=30)
    changed_prompt = _manifest(
        run_id="run-3",
        agent_model="qwen3:8b",
        system_prompt_sha256="9" * 64,
    )
    save_baseline(tmp_path, reference, {}, "baseline_v001")
    save_baseline(tmp_path, comparable, {}, "baseline_v001")
    save_baseline(tmp_path, changed_prompt, {}, "baseline_v001")
    assert comparison_status(reference, comparable) == "COMPARABLE"
    assert changed_variables(reference, comparable) == ["agent_model"]
    assert comparison_status(reference, changed_prompt) == "NOT_STRICTLY_COMPARABLE"
    assert changed_variables(reference, changed_prompt) == [
        "agent_model",
        "system_prompt_sha256",
    ]
    report = comparison_report(tmp_path)
    assert "qwen3:4b" in report
    assert "NOT_STRICTLY_COMPARABLE" in report


def test_model_identity_stability_covers_all_roles() -> None:
    before = _identities()
    assert verify_model_identity_stability(before, _identities()) == MODEL_ARTIFACT_STABLE
    changed = _identities(judge_digest="changed")
    assert (
        verify_model_identity_stability(before, changed)
        == MODEL_ARTIFACT_CHANGED_DURING_RUN
    )


@pytest.mark.parametrize(
    ("role", "expected_change"),
    [
        ("agent", "agent_digest"),
        ("judge", "judge_digest"),
        ("embedding", "embedding_digest"),
    ],
)
def test_digest_comparability_by_role(role: str, expected_change: str) -> None:
    reference_identities = _identities()
    candidate_identities = _identities()
    candidate_identities[role] = candidate_identities[role].model_copy(
        update={"digest": "changed"}
    )
    reference = _manifest(model_identities=reference_identities)
    candidate = _manifest(run_id="run-2", model_identities=candidate_identities)
    assert expected_change in changed_variables(reference, candidate)
    expected = "COMPARABLE" if role == "agent" else "NOT_STRICTLY_COMPARABLE"
    assert comparison_status(reference, candidate) == expected


def test_sidecar_is_immutable_and_reports_backfill_confidence(tmp_path: Path) -> None:
    identities = _identities()
    identities["agent"] = _identity(
        "agent:latest",
        "a",
        provenance="backfilled_post_run",
        verified=False,
    )
    sidecar = ModelIdentitySidecar(
        artifact_status="HISTORICAL_IDENTITY_BACKFILL",
        model_identities=identities,
    )
    path = write_identity_sidecar(tmp_path, sidecar)
    assert path.is_file()
    with pytest.raises(FileExistsError, match="上書きできません"):
        write_identity_sidecar(tmp_path, sidecar)
    assert artifact_identity_confidence(_manifest(model_identities=identities)) == (
        "BACKFILLED_UNVERIFIED"
    )


def test_metric_denominators_distinguish_parse_and_outcome_gate() -> None:
    cases = [
        SimpleNamespace(case_id="one", category="cat", expected_tools=[]),
        SimpleNamespace(case_id="two", category="cat", expected_tools=[]),
    ]
    rows = [
        {
            "case_id": "one",
            "category": "cat",
            "difficulty": "easy",
            "passed": True,
            "trace": {
                "route_category": "cat",
                "tool_calls": [],
                "tool_results": [],
                "invalid_tool_call_count": 0,
                "latency_ms": 10,
            },
            "process": {"outcome_gate_passed": True, "efficient": True},
            "outcome": {"pass": True, "correctness": 1, "completeness": 1, "groundedness": 1},
            "failure_causes": [],
        },
        {
            "case_id": "two",
            "category": "cat",
            "difficulty": "easy",
            "passed": False,
            "trace": None,
            "latency_ms": 20,
            "process": {"outcome_gate_passed": False, "efficient": False},
            "failure_causes": ["PLANNER_SCHEMA_ERROR"],
        },
    ]
    metrics, _, _ = summarize_rows(cases, rows)
    assert metrics.planner_parseable_count == 1
    assert metrics.planner_route_evaluable_count == 1
    assert metrics.tool_selection_evaluable_count == 1
    assert metrics.process_evaluable_count == 1
    assert metrics.process_efficient_count == 1
    assert metrics.process_inefficient_count == 0


def test_breakdowns_keep_each_baseline_of_the_same_model(tmp_path: Path) -> None:
    def results(path: Path, passed: bool, count: int) -> Path:
        row = {
            "case_id": "c1",
            "category": "tenant_location",
            "difficulty": "easy",
            "passed": passed,
            "trace": {
                "tool_results": [{"tool": "search_tenants", "result": {"count": count}}]
            },
        }
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        return path

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    baselines = tmp_path / "baselines"
    save_baseline(
        baselines,
        _manifest(),
        {"results.jsonl": results(artifacts / "v1.jsonl", False, 0)},
        "baseline_v001",
    )
    save_baseline(
        baselines,
        _manifest(run_id="run-2"),
        {"results.jsonl": results(artifacts / "v2.jsonl", True, 2)},
        "baseline_v002",
    )
    report = comparison_report(baselines)
    category = report.split("## By Category")[1].split("##")[0]
    assert "qwen3:1.7b (baseline_v001) | qwen3:1.7b (baseline_v002)" in category
    assert "| tenant_location | 0/1 (0.0%) | 1/1 (100.0%) |" in category
    assert "| 1 | 0 |" in report and "| 1 | 1 |" in report
