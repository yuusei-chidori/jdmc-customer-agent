---
name: run-controlled-experiment
description: Test one change to an LLM agent or its evaluation against several models and decide from per-case evidence whether to keep it. Use when changing prompts, planner rules, tool descriptions, retrieval, scoring rules or the default model.
---

# Run a Controlled Experiment

Change one variable, measure it on every reference model, and keep the change only when the evidence supports it.

## Before running

1. Read the project guide (`AGENTS.md`) for the reference models, the evaluation command, run time and known noise.
2. Create a branch and make exactly one change. Remove accidental edits (for example, duplicated lines in generated text) before measuring.
3. Run lint, type checks and tests. Add tests for new behavior.
4. Commit the change before evaluating so every result records the commit it ran against. When agent, scoring or data changed, tag that commit with the next `harness-vX.Y.Z` before the first run; the evaluation reads the version from the tag, so a tag added afterwards leaves every manifest with the previous version.
5. When only scoring changed, re-score the saved results first and predict the outcome per case.

## Run

1. Run the formal evaluation for every reference model sequentially in the background. Write each model's log and exit code to a scratch folder.
2. Do not edit tracked files while it runs.
3. Confirm every run recorded a stable model identity before using it.

## Decide

1. Compare each model with its previous formal result using `$analyze-eval-failures`.
2. Keep the change when the default model improves or holds and the targeted mechanism changes as intended. Report losses on other models with their cause; let the user decide when the default model and other models disagree.
3. Revert a change that makes the default model worse, and record the rejected candidate.
4. When a loop or an earlier measurement predicted a number, compare it with the formal result and explain any difference.

## Record

If the current tool is not allowed to run Git publication commands (see `$manage-model-evaluations`), prepare the commands and messages for the user instead of running them.

1. Commit the formal results with a message that lists the per-model change and its causes.
2. Push the tag together with the branch.
3. Put the verified numbers in the PR description.

## Subskills

```yaml
subskills:
  - manage-model-evaluations
  - analyze-eval-failures
```
