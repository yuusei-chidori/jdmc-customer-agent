---
name: audit-judge-reliability
description: Find where an LLM grader (LLM-as-judge) is wrong and replace it with deterministic checks where answers have a fixed shape. Use when a score changes without a behavior change, when a correct answer fails or a wrong answer passes, or before trusting a new grader or scoring rule.
---

# Audit Judge Reliability

Treat the grader as a component under test. Prefer deterministic checks for anything a rule can decide.

## Find disagreements

1. Sample failed cases whose answer looks correct and passed cases whose answer looks wrong or ungrounded.
2. Compare the grader's reasoning with the answer and the tool results. Count a grader error only when its reasoning contradicts them, and quote that reasoning briefly as evidence.
3. Look first at answer shapes that small graders handle badly: refusals ("cannot confirm"), clarification questions, answers that echo the question, and answers with missing required values.

## Replace with deterministic checks

1. Pick the narrowest rule that decides the shape: required values present (floors, numbers, dates, names), the expected route with no tool call for a clarification, or a refusal phrase with no value absent from the question and the tool results.
2. Keep the grader's verdict in the results and record each disagreement as a named failure cause (for example `JUDGE_REJECTED_*` or `JUDGE_ACCEPTED_*`) so disagreements stay countable.
3. Write tests for passing and failing examples taken from real answers, including the grader errors you found.
4. Before running any model, re-score the saved results with the new rule. Every change must be explained by the rule, and the grader errors you found must flip.
5. Then run the formal evaluation. With an unchanged agent, deterministic models must produce identical answers; only scores should move.

## Report

- Grader errors found, by direction (rejected correct, accepted wrong)
- The rule, the cases it covers, and its known blind spots (for example, invented text that contains no checkable value)
- Score changes caused only by scoring

## Subskills

```yaml
subskills:
  - analyze-eval-failures
```
