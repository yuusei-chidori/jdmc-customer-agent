# Usage

How to run the agent, evaluate models, run the self-improvement loop, run the staff trial, and change the data. For the design see [architecture.md](architecture.md); for exact formats see [specification.md](specification.md).

All store data is fictional (JDMC百貨店, みどり野).

## Running the CLI

The CLI is `jdmc-agent` (installed by `pip install -e ".[dev]"`) or `python -m jdmc_customer_agent.cli.main` with `PYTHONPATH=src`. Always run it from the repository root: the current directory is used as the project root for `agent/`, `data/`, `eval/` and `improvement/`.

Outside Docker, set the Ollama URL, because the built-in default is Docker's host name:

```bash
export OLLAMA_BASE_URL=http://localhost:11434
```

The CLI reads environment variables only; it does not load `.env`. Messages from the CLI are in Japanese. On a handled error it prints `エラー: ...` to standard error and exits with status 2.

## Commands

`--model` is accepted by the commands marked below and overrides `AGENT_MODEL` for that run. Model IDs must not contain spaces.

| Command | Options | What it does |
|---|---|---|
| `agent` | `--model`, `--debug` | Interactive chat on standard input. `exit`, `quit` or Ctrl-D ends it. `--debug` also prints a diagnostic trace (status, plan, executed calls, tool results) |
| `eval-smoke` | `--model` | Runs 8 fixed questions and records traces; fails only if something other than a planning error crashes. No scoring |
| `eval-offline` | `--model`, `--save-baseline`, `--smoke-artifact PATH` | Evaluates all golden cases. `--save-baseline` also captures model identities before and after, and saves a formal baseline. `--smoke-artifact` adds a smoke JSONL to that baseline |
| `model-preflight` | `--model` | Reads agent, judge and embedding model identities from Ollama, loads the golden set, prints the next baseline directory. No inference |
| `model-smoke` | `--model` | `model-preflight` then `eval-smoke` |
| `model-baseline` | `--model` | Preflight, smoke, full evaluation with identity checks, save baseline, rewrite the comparison report |
| `compare-baselines` | | Rewrites `eval/baselines/comparison_latest.md` from all saved baselines |
| `results-page` | | Builds `eval/reports/results-page.html` comparing each model's latest two baselines |
| `backfill-model-identities` | | Adds `model_identity.json` to existing baselines that lack it, using current Ollama metadata (marked as backfilled) |
| `calibrate-ood` | | Embeds the golden questions and reports the distribution of nearest-neighbour similarities |
| `eval-online` | `--query TEXT` (required), `--model` | Answers one question, then reports its nearest golden cases and whether it is `known`, `ood` or `threshold_unset`. For `ood`, drafts a golden candidate |
| `golden-split` | | Creates the working/hidden split for the current golden set. Refuses if the split file exists |
| `auto-improve` | `--model`, `--rounds N` (default 2), `--candidates N` (default 3) | Runs the self-improvement loop |
| `improve` | `--model` | Older single-candidate flow. It requires the latest offline result to have exactly 100 rows, so it does not run with the 319-case golden set; use `auto-improve` |
| `trial-server` | `--model`, `--host` (default `127.0.0.1`), `--port` (default `8080`) | Starts the staff trial chat and review pages |
| `trial-purge` | | Deletes trial records older than `TRIAL_RETENTION_DAYS` |
| `trial-export` | | Writes reviewed trial conversations as golden candidates |

Examples:

```bash
# One question
echo "駐車場の料金を教えてください" | jdmc-agent agent

# Chat with another model and show the plan
jdmc-agent agent --model qwen3:30b --debug

# Coverage check for a new question
OOD_THRESHOLD=0.65 jdmc-agent eval-online --query "ベビーカーの貸し出しはありますか？"

# Two rounds, two candidates each
jdmc-agent auto-improve --rounds 2 --candidates 2
```

## make targets

`make` runs the CLI in Docker (`docker compose run --rm harness ...`). The container reaches Ollama at `http://host.docker.internal:11434` unless `OLLAMA_BASE_URL` is set in `.env` or the environment. `src/`, `tests/` and `data/` are mounted read-only; `agent/`, `eval/` and `improvement/` are mounted read-write, so results land in your working tree.

| Target | Variables | Runs |
|---|---|---|
| `make build` | | Builds the image |
| `make check` | | `ruff check .`, `mypy`, `pytest` in the container |
| `make agent` | `MODEL` | `agent` |
| `make agent-debug` | `MODEL` | `agent --debug` |
| `make eval-smoke` | `MODEL` | `eval-smoke` |
| `make eval-offline` | `MODEL`, `SMOKE` | `eval-offline --save-baseline [--smoke-artifact $SMOKE]` (saves a formal baseline) |
| `make model-preflight` | `MODEL` (required) | `model-preflight` |
| `make model-smoke` | `MODEL` (required) | `model-smoke` |
| `make model-baseline` | `MODEL` (required) | `model-baseline` |
| `make reference-model-smoke` | | `model-smoke` for each model in `REFERENCE_MODELS` |
| `make reference-model-baselines` | | `model-baseline` for each reference model, then `compare-baselines`. Very slow |
| `make compare-baselines` | | `compare-baselines` |
| `make results-page` | | `results-page` |
| `make backfill-model-identities` | | `backfill-model-identities` |
| `make calibrate-ood` | | `calibrate-ood` |
| `make eval-online` | `QUERY`, `MODEL` | `eval-online --query "$QUERY"` |
| `make golden-split` | | `golden-split` |
| `make auto-improve` | `MODEL`, `ROUNDS` (2), `CANDIDATES` (3) | `auto-improve` |
| `make improve` | `MODEL` | `improve` (see above) |
| `make help` | | Short command list |

`REFERENCE_MODELS` in the `Makefile` is `gemma4:26b gpt-oss:20b qwen3:30b qwen3.6:35b-a3b mistral-small3.2:24b gemma4:12b`. Pull them first, or override: `make reference-model-smoke REFERENCE_MODELS="gemma4:26b qwen3:30b"`.

For targets that save baselines, `make` passes `HARNESS_GIT_COMMIT` and `HARNESS_VERSION` (the latest `harness-v*` tag) into the container, because the container has no `.git`. Without such a tag the version is left empty.

There is no `make` target for the trial server, and the compose file publishes no ports; run `trial-server` with the local CLI.

## Environment variables

See the table in [architecture.md](architecture.md#configuration). The most common ones:

| Variable | Default | Notes |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Use `http://localhost:11434` outside Docker |
| `OLLAMA_TIMEOUT_SECONDS` | `300` | Raise it for slow, large models |
| `AGENT_MODEL` | `gemma4:26b` | |
| `JUDGE_MODEL` | `qwen3:1.7b` | Changing it makes baselines not strictly comparable |
| `EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | |
| `IMPROVER_MODEL` | `gpt-oss:20b` | |
| `AGENT_CURRENT_DATE` | `2026-11-01` | `today` for the trial; evaluation requires the default |
| `AGENT_DATA_DIR` | `data` | Evaluation requires `data` |
| `OOD_THRESHOLD` | unset | |

## Evaluating and comparing models

1. Pull the agent, judge and embedding models.
2. Check that everything is in place without inference:

   ```bash
   jdmc-agent model-preflight --model gemma4:26b
   ```

3. Run the smoke check, then the formal baseline:

   ```bash
   jdmc-agent model-smoke --model gemma4:26b
   jdmc-agent model-baseline --model gemma4:26b
   ```

   With Docker: `make model-baseline MODEL=gemma4:26b`.

4. Repeat for other models. Each run adds `eval/baselines/<model>/baseline_vNNN/` and rewrites `eval/baselines/comparison_latest.md`.
5. Build the side-by-side page once a model has two baselines:

   ```bash
   jdmc-agent results-page
   ```

Notes:

- A full run evaluates 319 cases with the agent and the judge. Expect tens of minutes to hours per model depending on the model and hardware; run long jobs in the background.
- Do not edit `agent/` during a run. The manifest records fingerprints of the agent configuration, and model digests are checked before and after; if a model digest changes during the run, the baseline is not saved.
- The comparison report treats a run as comparable to the first run only when the agent model is the only change. A change to the judge, embedding model, dataset, prompts or configuration is listed under "Changed variables".
- Read failing cases in `results.jsonl` (`failure_causes`, `fact_check`, `trace`) before drawing conclusions. The judge is a small model and can be wrong, and some models vary between identical runs.
- `eval-offline` without `--save-baseline` writes only `eval/results/` and `eval/reports/`. Note that `make eval-offline` does pass `--save-baseline`.

## Self-improvement loop

1. The split file `eval/datasets/splits/golden_v001.json` ships with the repository (224 working, 95 hidden). Only if it is missing, create it:

   ```bash
   jdmc-agent golden-split
   ```

2. Pull the improver model (`gpt-oss:20b` by default) and run the loop:

   ```bash
   jdmc-agent auto-improve --rounds 2 --candidates 3
   ```

   The loop first evaluates the current `agent/` on all 319 cases, then evaluates each candidate on the 224 working cases and, if it improves, on the 95 hidden cases. It is as slow as several full evaluations.

3. Read `improvement/candidates/loop-<timestamp>/report.md`. For each attempt it shows the targeted failure, the edited file, the stage reached, the reason, and working/hidden pass counts.

### Acceptance rules

- Validation: the candidate's configuration must load, prompts must not be empty, it must not add names of tenants, facilities or events from the knowledge base, and it must not copy hidden-set questions.
- Working set: more passing cases than the base, with at most one previously passing case newly failing.
- Hidden set: no fewer passing cases than the base.
- After an acceptance, the accepted candidate becomes the base and the next round starts.

### Promoting a candidate

Accepted candidates are never applied automatically. To promote one:

1. Find the accepted candidate in the report (`candidate` column / `summary.json`), for example `improvement/candidates/loop-<timestamp>/round-1/candidate-2/`.
2. Compare its `agent/` with the repository's `agent/` and read `proposal.json`:

   ```bash
   diff -ru agent improvement/candidates/loop-<timestamp>/round-1/candidate-2/agent
   ```

3. Copy the changed file into `agent/`.
4. Run the checks and a formal evaluation for the models you care about (`make model-baseline MODEL=...` or `make reference-model-baselines`), and compare per case.
5. Submit the change on its own, separate from other changes, so its effect can be measured.

## Staff trial server

Start the server from the repository root (keep Ollama running):

```bash
OLLAMA_BASE_URL=http://localhost:11434 jdmc-agent trial-server --port 8090
```

- Chat page: `http://127.0.0.1:8090/`
- Review page: `http://127.0.0.1:8090/review`
- Stop with Ctrl-C. Records are kept in `trial-logs/trial.sqlite3` (ignored by git).

Options and behaviour:

- `--host` defaults to `127.0.0.1`. To let colleagues on the office network use it, bind to a private address of the machine or `0.0.0.0`; public addresses are refused, and requests from non-private addresses get 403.
- `AGENT_CURRENT_DATE=today` uses the real date. `AGENT_DATA_DIR` can point to another data directory (relative to the root) for the trial.
- Phone numbers and email addresses typed by testers are masked before they reach the agent and the log. Numbers published in the data directory are kept.
- Questions whose similarity to the nearest golden question is below `OOD_THRESHOLD` (0.65 if unset) are marked unfamiliar and listed under their own tab on the review page.
- The review page offers the views all, unreviewed, unfamiliar and problems (wrong or dangerous). Reviewers choose correct / wrong / dangerous and can add a corrected answer, a note and their initials.
- Records older than `TRIAL_RETENTION_DAYS` (90) are deleted at startup and hourly. `jdmc-agent trial-purge` deletes them on demand.

Export reviewed conversations:

```bash
jdmc-agent trial-export
```

This writes `eval/datasets/candidates/trial-<timestamp>.jsonl`. Nothing is added to the golden set automatically; a person decides which records become golden cases (see below).

A tester guide in Japanese is in [trial/stage1-guide.md](trial/stage1-guide.md).

## Changing the knowledge data

Store data must stay fictional. Do not add real store, brand, person or place names.

1. Edit the JSON files in `data/` following the schemas in [specification.md](specification.md#5-knowledge-base-data-files):
   - Give each record a new, stable ID.
   - For tenants, set `inquiry_extension` to the last 8 digits of `representative_phone` (digits only), or `null` with no phone. Loading fails otherwise.
   - Add `keywords` for aliases customers are likely to use.
   - Add the record's sources to `eval/datasets/source_catalog.json` and reference them in `source_ids`.
2. Try it with `jdmc-agent agent --debug` to see which tool calls and matches the question produces.
3. Run the tests.
4. Data changes can change golden answers. Re-check affected golden cases and re-run formal evaluations; results before and after a data change are not directly comparable.

## Adding or changing golden cases

1. Add lines to `eval/datasets/golden_v001.jsonl` following the [golden case schema](specification.md#6-golden-case-schema), and the same rows to `golden_v001.csv` for review.
   - Write `expected_answer_facts` so that checkable values appear in recognizable forms (`3階`, `B1F`, `11月3日`, full phone numbers, exact event titles). Values that also appear in the question are not required in the answer.
   - Phrase behaviour-only facts with a negation (for example 「別の階を案内しない」) so they are not value-checked.
   - Set `process_expectation.allowed_tools` and `max_tool_calls` to what a good plan needs.
   - Keep `snapshot_date` at `2026-11-01`.
2. Update the expected category and difficulty counts for the dataset in `EXPECTED_DISTRIBUTIONS` (`src/jdmc_customer_agent/evaluation/dataset.py`) and the counts in `eval/datasets/manifest.json`. The loader refuses a file whose counts do not match.
3. Add each new case ID to either `working` or `holdout` in `eval/datasets/splits/golden_v001.json`. `golden-split` will not overwrite the existing file. Keep existing assignments.
4. The embedding cache in `eval/embeddings/` is rebuilt automatically when the case IDs change.
5. A changed golden set makes earlier baselines not comparable. For a substantial change, consider a new dataset version: the version name is `GOLDEN_VERSION` in `src/jdmc_customer_agent/cli/main.py`, the file name must match it, and it needs its own entry in `EXPECTED_DISTRIBUTIONS`.

Candidates from `eval-online` and `trial-export` are drafts with `review_status: human_review_required`. Turn them into golden cases by hand using the steps above.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `エラー: Ollamaへの接続に失敗しました: http://host.docker.internal:11434` | Running outside Docker with the default URL. Set `OLLAMA_BASE_URL=http://localhost:11434` |
| `Ollamaへの接続に失敗しました` with the right URL | Ollama is not running (`ollama serve`), or the model is not pulled: a missing model makes Ollama return an HTTP error, which is reported the same way. Check `ollama list` |
| `OllamaにModelがありません: <model>` | The preflight could not find the model. `ollama pull <model>`; the name must match `ollama list` exactly, including the tag |
| `Ollama推論が300秒でtimeoutしました` | Large model or busy machine. Raise `OLLAMA_TIMEOUT_SECONDS`, and do not run several evaluations at once |
| `基準日 ... が golden_v001 の基準日 ... と異なります` | Evaluation with `AGENT_CURRENT_DATE` other than `2026-11-01`. Unset it |
| `データ ... は golden_v001 の基準データ data/ と異なります` | Evaluation with `AGENT_DATA_DIR` other than `data`. Unset it |
| `Golden Datasetの読み込みに失敗しました` or `カテゴリ配分が不正です` | The golden file does not validate, or its counts differ from `EXPECTED_DISTRIBUTIONS` |
| `Goldenの分割がありません` | Run `jdmc-agent golden-split` |
| `Planner出力を検証できませんでした` (PlanningError) | The model produced an invalid plan twice. In `agent`, this ends the session; in evaluations it fails only that case (`PLANNER_SCHEMA_ERROR`). Try `--debug`, another model, or check edits to `agent/config/` |
| Ollama rejects the JSON schema | Ollama's grammar conversion does not accept `\d` in `pattern`. Use `[0-9]` in any schema you add |
| A loop over models runs only once in zsh | zsh does not split `$MODELS` into words. List the models literally (`for m in gemma4:26b qwen3:30b; do ...; done`) or use `${=MODELS}` |
| Trial page does not open | Check the port in the URL. Port 8080 (the default) may be in use by something else; use `--port` |
| Trial answer says 「回答を作成できませんでした」 | The agent raised an error (often Ollama is down). The error is stored with the conversation |
| `make` cannot reach Ollama on Linux | The compose file maps `host.docker.internal` to the host gateway; make sure Ollama listens on an address reachable from containers (for example `OLLAMA_HOST=0.0.0.0`) |
