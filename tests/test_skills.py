from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SKILLS = ROOT / ".agents" / "skills"
NAMES = sorted(path.name for path in SKILLS.iterdir() if path.is_dir())


def _skill(name: str) -> tuple[dict[str, str], str]:
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    assert match, f"{name}: frontmatter missing"
    return yaml.safe_load(match.group(1)), match.group(2)


def _subskills(body: str) -> list[str]:
    section = body.split("## Subskills", 1)[1]
    block = re.search(r"```yaml\n(.*?)```", section, re.DOTALL)
    assert block
    return list(yaml.safe_load(block.group(1))["subskills"])


@pytest.mark.parametrize("name", NAMES)
def test_skill_follows_the_project_format(name: str) -> None:
    frontmatter, body = _skill(name)
    assert set(frontmatter) == {"name", "description"}
    assert frontmatter["name"] == name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) and len(name) <= 64
    assert len(body.splitlines()) < 500
    assert all(sub in NAMES for sub in _subskills(body))
    interface = yaml.safe_load((SKILLS / name / "agents" / "openai.yaml").read_text())
    assert f"${name}" in interface["interface"]["default_prompt"]


@pytest.mark.parametrize("name", NAMES)
def test_claude_code_links_to_the_same_skill(name: str) -> None:
    link = ROOT / ".claude" / "skills" / name
    assert link.is_symlink()
    assert link.resolve() == (SKILLS / name).resolve()


def test_claude_code_has_no_skill_of_its_own() -> None:
    assert sorted(path.name for path in (ROOT / ".claude" / "skills").iterdir()) == NAMES


def test_subskills_have_no_cycles() -> None:
    graph = {name: _subskills(_skill(name)[1]) for name in NAMES}

    def visit(name: str, path: tuple[str, ...]) -> None:
        assert name not in path, " -> ".join((*path, name))
        for sub in graph[name]:
            visit(sub, (*path, name))

    for name in NAMES:
        visit(name, ())


def _write(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def test_compare_runs_separates_scoring_from_answer_changes(tmp_path: Path) -> None:
    before = _write(
        tmp_path / "before.jsonl",
        [
            {"case_id": "a", "passed": False, "final_answer": "x", "failure_causes": ["F"]},
            {"case_id": "b", "passed": True, "final_answer": "y", "failure_causes": []},
        ],
    )
    after = _write(
        tmp_path / "after.jsonl",
        [
            {"case_id": "a", "passed": True, "final_answer": "x", "failure_causes": []},
            {"case_id": "b", "passed": False, "final_answer": "z", "failure_causes": ["G"]},
        ],
    )
    script = SKILLS / "analyze-eval-failures" / "scripts" / "compare_runs.py"
    output = subprocess.run(
        [sys.executable, str(script), str(before), str(after)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "pass: 1 -> 1" in output
    assert "answers changed: 1" in output
    assert "a [same answer]" in output
    assert "b [answer changed] causes: G" in output
