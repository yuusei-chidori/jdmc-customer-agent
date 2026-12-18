---
name: analyze-eval-failures
description: Explain why an LLM evaluation run failed or why its score changed, case by case, from raw per-case results. Use after any evaluation run, when comparing two runs, before claiming a change helped or hurt, or before writing numbers into a report.
---

# Analyze Evaluation Failures

Turn per-case results into verified explanations. Scores alone hide noise, grader errors and side effects.

## Inputs

- One or two per-case result files (JSONL, one case per line). Read the project guide (`AGENTS.md`) for their location and field names.
- The golden case file with expected facts and limits.

## Workflow

1. Run `scripts/compare_runs.py <before.jsonl> <after.jsonl>` to list pass/fail changes, answer changes and failure-cause counts. Use `--id`, `--passed`, `--answer` and `--causes` when the field names differ.
2. Check reproducibility before interpreting a change. If a deterministic model changed answers with an unchanged agent, the run conditions differ; stop and find out why. For a non-deterministic model, measure how many answers change between identical runs and treat changes of that size as noise.
3. Separate scoring changes from behavior changes. When only the grader or scoring rules changed, every pass/fail change must come with an identical answer.
4. For each changed or failed case, open the trace: plan, tool calls, tool results, final answer and grader reasoning. Classify the cause as one of:
   - agent behavior (wrong route, wrong arguments, missing search, wrong or incomplete answer)
   - test limit (for example, more tool calls than the case allows while the answer is correct)
   - grader error (the grader's reasoning contradicts the answer or the tool results)
   - noise (a non-deterministic model changed without a related change)
5. Group failures by cause and by category. Report counts, then two or three representative cases with the actual question and answer.
6. When a change targets a mechanism (for example, a routing rule), measure that mechanism directly across models, not only the total score.
7. Write every number you report from the files, never from memory or prediction. Recount after editing a claim.

## Output

- Score per model, before and after
- Changed cases with cause and evidence
- Grader errors found, with the grader's own reasoning quoted briefly
- Side effects on other models
- Open questions that need a human decision (for example, whether a test limit is too strict)

## Subskills

```yaml
subskills: []
```
