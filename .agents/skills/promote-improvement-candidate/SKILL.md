---
name: promote-improvement-candidate
description: Run this repository's self-improvement loop and promote an accepted candidate into agent/ through its own reviewed PR. Use when asked to run auto-improve, to review loop results, or to promote a loop candidate.
---

# Promote an Improvement Candidate

The loop proposes edits to `agent/config/` and `agent/prompts/` and judges them on the working and hidden golden sets. It never writes to `agent/` itself (decision `IMPROVE-001`).

## Run the loop

1. Make sure `eval/datasets/splits/golden_v001.json` exists (`make golden-split` creates it once; never regenerate a committed split).
2. Run `auto-improve --rounds 2 --candidates 3` in the background on a clean `main` (40 to 50 minutes). It writes `improvement/candidates/loop-<timestamp>/` with `report.md` and `summary.json`.
3. Do not target hidden-set cases. Each candidate focuses on a different working-set failure; never paste a hidden question into a prompt.

## Review an accepted candidate

1. Diff every file in the accepted candidate against the current `agent/`. Note the files and lines it changed.
2. Remove accidental edits such as duplicated lines, but keep the rule that was measured. Any edit changes the prompt, so the formal evaluation decides, not the loop's numbers.
3. Check whether the base the loop measured is still current. If `agent/` has changed since the run, re-run the loop or treat the candidate as a new experiment.

## Promote

1. Deliver the candidate with `$deliver-pr`. The change commit message names the loop run and its working and hidden scores.
2. In the analysis, compare the loop's predicted score with the formal result, and measure the targeted mechanism (for example, routing counts) on every model to find side effects.
3. Report losses on other models and let the user decide whether the default model's gain is enough.
4. After merging, remove extra worktrees or copies used for the loop run.

## Subskills

```yaml
subskills:
  - deliver-pr
```
