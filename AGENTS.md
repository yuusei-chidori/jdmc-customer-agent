# JDMC Customer Agent Harness

A Japanese customer-service agent for JDMC百貨店, a fictional department store, that answers only from a small knowledge base, plus the harness that evaluates and improves it. Everything runs on local Ollama models (decision `MODEL-001`). All store data is fictional; keep it that way.

## Layout

- `src/jdmc_customer_agent/agent/`: planner (JSON plan of tool calls) and answer generation
- `src/jdmc_customer_agent/tools/knowledge.py`: knowledge-base search over `data/`
- `src/jdmc_customer_agent/evaluation/`: offline evaluation, judge, fact checks (`facts.py`), process checks, baselines
- `src/jdmc_customer_agent/improvement/loop.py`: self-improvement loop over the working/hidden golden split
- `src/jdmc_customer_agent/trial/`: staff trial chat and review pages (`trial-server`), personal-data filter and the 90-day log in `trial-logs/`
- `agent/config/`, `agent/prompts/`: the only files the improvement loop may edit
- `data/`: the fictional store's knowledge base (snapshot 2026-11-01)
- `eval/datasets/golden_v001.jsonl`: 319 golden cases; `eval/datasets/splits/golden_v001.json`: working / hidden split
- `eval/baselines/<model>/baseline_vNNN/`: formal results (`results.jsonl`, `report.md`, `manifest.json`), created by `model-baseline`
- `decisions/decision-register.yaml`: project decisions
- `docs/`: architecture, specification and usage

## Models

| Role | Default | Override |
|---|---|---|
| Agent | gemma4:26b | `AGENT_MODEL` / `MODEL=` |
| Judge | qwen3:1.7b | `JUDGE_MODEL` |
| Improvement proposer | gpt-oss:20b | `IMPROVER_MODEL` |
| Embedding | qwen3-embedding:0.6b | `EMBEDDING_MODEL` |

The six reference agent models for formal comparisons are gemma4:26b, gpt-oss:20b, qwen3:30b, qwen3.6:35b-a3b, mistral-small3.2:24b and gemma4:12b (`REFERENCE_MODELS` in the Makefile). The fixed current date is 2026-11-01 (the golden snapshot); `AGENT_CURRENT_DATE=today` uses the real date for trials, and evaluations refuse any date other than the snapshot.

## Commands

`make` targets run through Docker (`make help`). When the Docker daemon is off, run the CLI directly:

```bash
OLLAMA_BASE_URL=http://localhost:11434 PYTHONPATH=src AGENT_MODEL=gemma4:26b .venv/bin/python -m jdmc_customer_agent.cli.main model-baseline
```

Checks: `.venv/bin/ruff check src tests`, `.venv/bin/mypy`, `PYTHONPATH=src .venv/bin/python -m pytest -q`.

## Pitfalls

- In zsh, `for m in $MODELS` does not split a variable into words. List models literally.
- Do not edit tracked files while `model-baseline` runs; it fingerprints the config before and after.
- Some models are not fully deterministic even at temperature 0 and seed 42 (gpt-oss:20b changes many answers between identical runs). Compare runs case by case before claiming a change helped.
- Ollama's JSON grammar rejects `\d` in schema patterns; use `[0-9]`.
- The judge is lenient and sometimes wrong. Verify claims against `results.jsonl` traces, not only scores.
- A six-model formal evaluation on 319 cases takes several hours; run it in the background.

## Delivery rules

- Every PR follows implement → evaluate → commit → open the PR (`DELIVERY-001`).
- A change to `agent/`, `src/` or the golden data gets a six-model formal evaluation and a new `harness-vX.Y.Z` tag on the change commit, created before the evaluation starts.
- Loop candidates are promoted only in their own PR (`IMPROVE-001`).
- Run `$check-sensitive-information` before staging.

## Skills

Skills live in `.agents/skills/<name>/` (Codex reads `agents/openai.yaml`); `.claude/skills/<name>` links to the same directory for Claude Code (`SKILL-001`). Create new ones with `$create-skill`.
