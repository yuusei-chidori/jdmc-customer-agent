from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from jdmc_customer_agent.agent.planner import Planner, load_planner_guide

ROOT = Path(__file__).parents[1]
CONFIG = ROOT / "agent" / "config"


def _copy_config(tmp_path: Path) -> Path:
    config = tmp_path / "config"
    shutil.copytree(CONFIG, config)
    return config


def test_guide_lists_routes_tool_arguments_and_examples() -> None:
    guide = load_planner_guide(CONFIG)
    assert "- tenant_contact:" in guide
    assert "- search_events:" in guide
    assert "  - month:" in guide
    assert "引数なし（arguments は {}）" in guide
    assert "問い合わせ: ブランドAは何階にありますか？" in guide


def test_planner_request_contains_guide(fake_provider_factory: object) -> None:
    plan = {"route_category": "clarification", "clarification_required": True, "tool_calls": []}
    provider = fake_provider_factory([json.dumps(plan)])  # type: ignore[operator]
    Planner(provider, "m", ROOT / "agent" / "prompts").plan("質問", "2026-09-12")
    request = provider.prompts[0]  # type: ignore[attr-defined]
    assert "## 利用可能なTool" in request
    assert request.rstrip().endswith("問い合わせ: 質問")


def test_unknown_argument_in_tool_descriptions_is_rejected(tmp_path: Path) -> None:
    config = _copy_config(tmp_path)
    path = config / "tool_descriptions.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("    floor:", "    tenant_floor:"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="実装にない引数"):
        load_planner_guide(config)


def test_unknown_argument_in_few_shot_is_rejected(tmp_path: Path) -> None:
    config = _copy_config(tmp_path)
    path = config / "few_shot.json"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('{"query": "ブランドB"}', '{"tenant_name": "ブランドB"}'), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="few_shot.json"):
        load_planner_guide(config)


def test_few_shot_does_not_leak_knowledge_base_entities() -> None:
    few_shot = (CONFIG / "few_shot.json").read_text(encoding="utf-8")
    data = ROOT / "data"
    names = [item["name"] for item in json.loads((data / "tenants.json").read_text())]
    names += [item["name"] for item in json.loads((data / "nearby_facilities.json").read_text())]
    names += [item["title"] for item in json.loads((data / "events_2026.json").read_text())]
    leaked = [name for name in names if name in few_shot]
    assert not leaked
