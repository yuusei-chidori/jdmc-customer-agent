from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = (ROOT / "Makefile").read_text(encoding="utf-8")


def _recipe(target: str) -> str:
    marker = f"{target}:"
    start = MAKEFILE.index(marker)
    remainder = MAKEFILE[start + len(marker) :]
    next_target = remainder.find("\n\n")
    return remainder if next_target < 0 else remainder[:next_target]


def test_model_is_required_before_workflow_execution() -> None:
    recipe = _recipe("require-model")
    assert 'test -n "$(strip $(MODEL))"' in recipe
    assert "MODEL is required" in recipe
    for target in ("model-preflight", "model-smoke", "model-baseline"):
        assert f"{target}: require-model" in MAKEFILE


def test_model_workflow_command_construction() -> None:
    assert "$(COMPOSE) $(MODEL_ENV) harness model-preflight" in _recipe(
        "model-preflight"
    )
    assert "$(COMPOSE) $(MODEL_ENV) harness model-smoke" in _recipe("model-smoke")
    baseline = _recipe("model-baseline")
    assert "$(COMPOSE) $(MODEL_ENV) $(EVAL_METADATA_ENV) harness model-baseline" in (
        baseline
    )


def test_agent_debug_reuses_model_override() -> None:
    assert "$(COMPOSE) $(MODEL_ENV) harness agent --debug" in _recipe("agent-debug")


def test_reference_model_baseline_order_is_deterministic() -> None:
    models = MAKEFILE.split("REFERENCE_MODELS = ", 1)[1].splitlines()[0]
    assert models.split() == [
        "gemma4:26b",
        "gpt-oss:20b",
        "qwen3:30b",
        "qwen3.6:35b-a3b",
        "mistral-small3.2:24b",
        "gemma4:12b",
    ]
    recipe = _recipe("reference-model-baselines")
    assert "WARNING: heavy evaluation" in recipe
    assert "$(MAKE) model-baseline MODEL=$$model" in recipe
    assert recipe.rfind("$(MAKE) compare-baselines") > recipe.index("model-baseline")
