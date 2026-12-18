---
name: create-skill
description: Create or revise repository Skills under .agents/skills. Use when adding reusable workflows, splitting responsibilities between Skills, or validating Skill naming, structure, dependencies, and metadata.
---

# Create Project Skills

Create concise, reusable Skills for this repository.

## Rules

1. Read the project sources relevant to the workflow.
2. Name every Skill `<verb-led-name>` using lowercase kebab-case and at most 64 characters.
3. Include a phase, milestone, episode, or release identifier in the name only when the Skill's procedure and trigger are intrinsically limited to that scope. Omit lifecycle identifiers from reusable workflows, even when the first caller belongs to one phase.
4. Before naming, test whether the same procedure can serve a later phase without changing its core workflow. If yes, use a scope-neutral name and let the orchestration Skill provide phase-specific context.
5. Create `.agents/skills/<skill-name>/SKILL.md`; keep frontmatter limited to `name` and `description`.
6. Include a `## Subskills` section containing a YAML `subskills` list. Use `[]` when none are required.
7. Keep the body imperative, focused on non-obvious procedure, and under 500 lines.
8. Add `agents/openai.yaml` with a prompt that explicitly mentions `$<skill-name>`.
9. Link `.claude/skills/<skill-name>` to `../../.agents/skills/<skill-name>` so Claude Code loads the same Skill. Never copy the directory.
10. Do not add auxiliary README, installation, changelog, or quick-reference files.
11. Validate with the standard `skill-creator` `quick_validate.py` script and `tests/test_skills.py`, and resolve every error.

## Project facts

Keep repository paths, commands and model roles in `AGENTS.md`. Reusable Skills refer to the project guide instead of hard-coding them.

## Dependency design

List only Skills that the workflow actually invokes. Prevent cycles. Prefer orchestration Skills with several subskills over duplicating their procedures.

## Subskills

```yaml
subskills: []
```
