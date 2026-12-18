---
name: manage-make-workflows
description: Maintain repository Make targets as a safe, documented command interface. Use when adding, revising, reviewing, or testing Makefile targets, variables, prerequisite checks, help output, convenience workflows, or README command documentation.
---

# Manage Make Workflows

## Purpose

Keep the Makefile a predictable human-facing interface over existing project commands.

## Workflow

1. Read the complete existing Makefile and related README command documentation before editing.
2. Identify shared command prefixes, variables, target dependencies, runtime overrides, and naming conventions.
3. Reuse existing targets and variables when composing higher-level workflows.
4. Keep required inputs explicit. Fail before side effects with a concise example when a variable such as `MODEL` or `QUERY` is mandatory.
5. Do not rewrite persistent configuration when a runtime override already exists.
6. Make expensive, destructive, or publishing targets explicit; never attach them to a default, check, build, or lightweight target.
7. Add a warning to expensive workflows and document their cost and side effects.
8. Keep `.PHONY`, `make help`, and README command documentation synchronized with target changes.
9. Document exact invocation examples and whether a target creates immutable or versioned artifacts.
10. Verify command construction with `make -n` when executing the underlying workflow would be costly or unsafe.
11. Run lightweight targets and repository checks where practical, then run `git diff --check`.

## Composition Rules

- Prefer delegating to an existing Make target with `$(MAKE)` over duplicating its recipe.
- Preserve failure propagation and deterministic ordering in sequential convenience targets.
- Quote user-provided values at the boundary where shell interpretation is possible.
- Keep environment overrides scoped to the command that needs them.
- Do not introduce hidden network, inference, publication, or deletion behavior.
- Preserve existing target behavior unless the task explicitly authorizes a compatibility change.

## Validation

Check required-variable errors, dry-run command construction, aggregate ordering, help output, README examples, existing workflow compatibility, and absence of unintended execution during dry runs.

## Handoff

Report changed targets, required variables, heavy-operation warnings, documentation, tests, and any workflow deliberately not executed.

## Subskills

```yaml
subskills: []
```
