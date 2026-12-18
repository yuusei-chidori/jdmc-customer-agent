from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from jdmc_customer_agent.cli.main import _cases, _model_identities, parser
from jdmc_customer_agent.common.settings import Settings
from jdmc_customer_agent.evaluation import baselines
from jdmc_customer_agent.evaluation.baselines import create_offline_manifest


def test_default_model_is_used_without_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    assert Settings.from_env(tmp_path).agent_model == "gemma4:26b"


def test_environment_model_preserves_existing_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_MODEL", "qwen3:4b")
    assert Settings.from_env(tmp_path).agent_model == "qwen3:4b"


def test_cli_model_overrides_environment_without_changing_other_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_MODEL", "qwen3:1.7b")
    monkeypatch.setenv("JUDGE_MODEL", "judge:fixed")
    monkeypatch.setenv("EMBEDDING_MODEL", "embedding:fixed")
    arguments = parser().parse_args(["eval-offline", "--model", "granite3.3:2b"])
    settings = Settings.from_env(tmp_path).with_agent_model(arguments.model)
    assert settings.agent_model == "granite3.3:2b"
    assert settings.judge_model == "judge:fixed"
    assert settings.embedding_model == "embedding:fixed"


@pytest.mark.parametrize("model", ["", "   ", "bad model"])
def test_empty_or_invalid_model_override_is_rejected(
    tmp_path: Path, model: str
) -> None:
    with pytest.raises(ValueError):
        Settings.from_env(tmp_path).with_agent_model(model)


def test_make_model_is_passed_to_container() -> None:
    root = Path(__file__).resolve().parents[1]
    makefile = (root / "Makefile").read_text(encoding="utf-8")
    assert "MODEL_ENV = $(if $(strip $(MODEL)),-e AGENT_MODEL=$(strip $(MODEL)),)" in makefile
    assert "$(COMPOSE) $(MODEL_ENV) harness agent" in makefile


def test_make_without_model_does_not_mask_environment() -> None:
    root = Path(__file__).resolve().parents[1]
    makefile = (root / "Makefile").read_text(encoding="utf-8")
    assert "$(if $(strip $(MODEL))" in makefile


def test_manifest_records_effective_agent_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(baselines, "get_git_commit", lambda root: "a" * 40)
    monkeypatch.setattr(
        baselines, "get_harness_version", lambda root, commit: "harness-v0.1"
    )
    case = SimpleNamespace(
        case_id="case-1", category="tenant_location", expected_tools=["search_tenants"]
    )
    row = {
        "case_id": "case-1",
        "category": "tenant_location",
        "difficulty": "easy",
        "passed": True,
        "outcome": {
            "pass": True,
            "correctness": 1,
            "completeness": 1,
            "groundedness": 1,
        },
        "trace": {
            "route_category": "tenant_location",
            "tool_calls": [{"tool": "search_tenants"}],
            "tool_results": [{"result": {"count": 1}}],
            "invalid_tool_call_count": 0,
            "latency_ms": 10,
        },
    }
    manifest = create_offline_manifest(
        tmp_path,
        agent_model="granite3.3:2b",
        judge_model="qwen3:1.7b",
        embedding_model="qwen3-embedding:0.6b",
        agent_current_date="2026-09-12",
        dataset_version="golden_v002",
        run_id="run-1",
        cases=[case],
        rows=[row],
        started_at="2026-09-12T00:00:00Z",
        completed_at="2026-09-12T00:00:01Z",
        model_metadata={
            "resolved_model_digest": "c" * 64,
            "quantization": "Q4_K_M",
            "parent_model": "liquidai/model:q4_k_m",
        },
    )
    assert manifest.agent_model == "granite3.3:2b"
    assert manifest.judge_model == "qwen3:1.7b"
    assert manifest.embedding_model == "qwen3-embedding:0.6b"
    assert manifest.resolved_model_digest == "c" * 64
    assert manifest.quantization == "Q4_K_M"
    assert manifest.parent_model == "liquidai/model:q4_k_m"


def test_agent_judge_and_embedding_identities_are_captured(tmp_path: Path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        agent_model="agent:latest",
        judge_model="judge:fixed",
        embedding_model="embedding:fixed",
    )

    class MetadataProvider:
        def model_metadata(self, model: str) -> dict[str, object]:
            return {
                "resolved_model_id": model,
                "digest": f"digest-{model}",
                "quantization": None,
                "parameter_size": None,
                "size_bytes": None,
                "parent_model": None,
                "captured_at": "2026-09-13T00:00:00Z",
            }

    identities = _model_identities(settings, MetadataProvider())  # type: ignore[arg-type]
    assert list(identities) == ["agent", "judge", "embedding"]
    assert identities["agent"].requested_model_id == "agent:latest"
    assert identities["judge"].digest == "digest-judge:fixed"
    assert identities["embedding"].digest == "digest-embedding:fixed"


def test_current_date_can_follow_the_clock_for_trials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_CURRENT_DATE", "today")
    assert Settings.from_env(tmp_path).agent_current_date == date.today()


def test_evaluation_refuses_a_date_other_than_the_golden_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_CURRENT_DATE", "2026-12-01")
    settings = Settings.from_env(Path(__file__).parents[1])
    with pytest.raises(RuntimeError, match="基準日"):
        _cases(settings)
    assert len(_cases(settings, evaluation=False)) == 319
