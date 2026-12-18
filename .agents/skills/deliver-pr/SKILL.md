---
name: deliver-pr
description: Deliver one change to this repository as a pull request in the required order — implement, evaluate, commit, open. Use when starting any change that will become a PR, or when the user says to go ahead with the next planned change.
---

# Deliver a Pull Request

Follow decision `DELIVERY-001` in `decisions/decision-register.yaml`. Never open a PR before its evaluation is finished.

## Workflow

1. Start from an up-to-date `main` and create a branch named `feat/<topic>` or `fix/<topic>`.
2. Implement one bounded change. Match the surrounding code, add tests, and update `README.md` when behavior or scoring changes.
3. Run lint, type checks and tests (commands in `AGENTS.md`).
4. Evaluate:
   - For changes to `agent/`, `src/`, scoring or golden data, run `$run-controlled-experiment` on all six reference models.
   - For documentation, skills or tooling only, validate what changed instead (for example, run the scripts and validators) and say in the PR description why no model evaluation was needed.
5. Run `$check-sensitive-information` before staging. Stage named paths only; never stage `.DS_Store` or scratch files.
6. Commit in logical steps: the change, then the formal results. Push the harness tag created before the evaluation.
7. Push and open the PR with a summary, the evaluation table, findings (including losses and noise) and a test plan.
8. Tell the user the result in plain language, including anything that needs their decision. Do not merge; the user merges.
9. After the user merges, update `main`, delete the merged branch, and update affected entries in the decision register.

## Subskills

```yaml
subskills:
  - run-controlled-experiment
  - check-sensitive-information
```
