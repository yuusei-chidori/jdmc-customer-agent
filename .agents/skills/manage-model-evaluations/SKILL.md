---
name: manage-model-evaluations
description: Manage model evaluations, model comparisons, baselines, benchmarks, Ollama or Judge experiments, and evaluation artifacts with reproducible manifests and isolated variables.
---

# Manage Model Evaluations

Preserve reproducibility and comparability when evaluating models in this repository.

## Evaluation workflow

1. Treat a model difference as runtime configuration; do not create a model-specific Git branch.
2. Use a branch only to isolate an Agent, Planner, Evaluation, or Harness architecture or implementation difference.
3. Before evaluation, record the Git commit, harness version, dataset version, Prompt and Config fingerprints, Agent model, Judge model, Embedding model, and fixed current date.
4. Prefer `make model-baseline MODEL=<model-id>` for a formal model evaluation so preflight, Smoke, full evaluation, identity verification, persistence, and comparison stay coupled.
5. Obtain a formal Baseline before running `make improve`.
6. Save every formal run under `eval/baselines/<normalized-model-id>/<baseline-version>/` with a `manifest.json`.
7. Never overwrite an existing formal Baseline. Use the next version or a distinct run ID.
8. Run `make compare-baselines` after adding a Baseline and inspect its comparability result.
9. Use `make reference-model-baselines` only when the user explicitly intends to rerun all reference models; it is a heavy multi-model workflow.

## Variable isolation

For an Agent Model comparison, change only `agent_model`. Keep the Harness, Dataset, Prompt, Routing, Retrieval, Tool descriptions, Few-shot configuration, Judge model, and Embedding model fixed.

Evaluate Agent Model changes and Judge Model changes as separate experiments. If multiple variables differ, label the run `NOT_STRICTLY_COMPARABLE`; do not present it as a pure Model comparison.

## Runtime and quality changes

Treat crash handling, timeout handling, checkpoint corruption, schema implementation defects, and artifact persistence failures as runtime bugs.

Treat Prompt, Few-shot, Routing, Tool description, and Model changes as quality variables. Record every quality variable in the manifest and comparison report.

## Artifact requirements

- Keep the original Ollama Model ID in the manifest and normalize only its filesystem directory.
- Treat the model tag as a request, not an immutable artifact identity. Capture Agent, Judge, and Embedding digests from Ollama before and after every formal run.
- Record requested and resolved IDs, digest, quantization, parameter size, byte size, parent model, capture time, provenance, and whether the identity was verified against the run. Use `null` for unavailable metadata; never infer it.
- Require a digest whenever a `:latest` tag is used.
- Save a formal Baseline only when all three preflight and postflight identities are stable. Mark a changed artifact `MODEL_ARTIFACT_CHANGED_DURING_RUN` and do not publish that run as a normal formal Baseline.
- Distinguish runtime evidence (`runtime_captured`) from historical metadata captured after a run (`backfilled_post_run`). Never mark a backfilled digest verified without contemporaneous evidence.
- Allow Agent model and Agent digest to vary in a strict Agent comparison. Require Judge and Embedding tags and digests to match.
- Include results and report artifacts. Track optional Smoke, OOD calibration, and Online Evaluation artifacts explicitly as present or missing.
- Preserve the SHA256 fingerprints for the system Prompt, Routing, Retrieval, Tool descriptions, and Few-shot configuration.
- Issue a unique run ID linking the manifest, results, report, Trace, and Online artifacts.
- Keep decisions and rationale out of derived comparison fields; comparison metadata records conditions, not decision history.

## Git boundary

Do not create branches merely to store evaluation artifacts or model configurations. Codex must not run `git add`, `git commit`, `git push`, or `git tag`; the user performs Git publication operations.

## Subskills

```yaml
subskills: []
```
