# JDMC Customer Agent Harness

[日本語版 README](README.ja.md)

A Japanese customer-service agent for a department store, together with the harness that evaluates and improves it. Everything runs locally on [Ollama](https://ollama.com/); no cloud API is called.

The store is **JDMC百貨店 (JDMC Department Store)** in the town of みどり野 (Midorino), 東京都みどり区. **The store, its town, its tenants, events, phone numbers and nearby facilities are all fictional.** Any resemblance to a real store or brand is unintended.

## What is in this repository

- **Agent**: answers customer questions in Japanese, using only a small structured knowledge base (`data/`). A planner model turns the question into a JSON plan of tool calls, the tools search the knowledge base, and the same model writes the answer from the search results. When the target is unclear it asks back; when the information is not in the data it says so.
- **Offline evaluation harness**: 319 golden cases (`golden_v001`), deterministic fact and process checks, an LLM judge, and formal baselines with manifests and configuration fingerprints so that runs can be compared.
- **Self-improvement loop**: an LLM proposes edits to the agent's prompts and configuration; each candidate is checked on a working set and then on a hidden set. Accepted candidates are never applied automatically.
- **Staff trial pages**: a small local web server with a chat page and a review page, personal-data redaction, a 90-day log, and export of reviewed conversations as golden-case candidates.

## Requirements

- Python 3.13
- Ollama running locally (default `http://localhost:11434` when run outside Docker)
- Enough memory for the models below (the default agent model is a 26B model)
- Optional: Docker with Compose, for the `make` targets

Default models:

| Role | Default model | Environment variable |
|---|---|---|
| Agent (planner and answers) | `gemma4:26b` | `AGENT_MODEL` |
| Judge | `qwen3:1.7b` | `JUDGE_MODEL` |
| Embedding (coverage / OOD checks) | `qwen3-embedding:0.6b` | `EMBEDDING_MODEL` |
| Improvement proposer | `gpt-oss:20b` | `IMPROVER_MODEL` |
| Golden-candidate generator | `qwen3:1.7b` | `GOLDEN_GENERATOR_MODEL` |

```bash
ollama pull gemma4:26b
ollama pull qwen3:1.7b
ollama pull qwen3-embedding:0.6b
ollama pull gpt-oss:20b   # only needed for the self-improvement loop
```

Any other Ollama model can be used as the agent with `--model` or `AGENT_MODEL`.

## Quick start

Run all commands from the repository root (the CLI uses the current directory as the project root).

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# The built-in default points at Docker's host name, so set this when running locally
export OLLAMA_BASE_URL=http://localhost:11434
```

Ask one question (the `agent` command reads questions from standard input, so it can be piped):

```bash
echo "化粧品売場は何階ですか？" | .venv/bin/jdmc-agent agent
```

Interactive chat (type `exit` or press Ctrl-D to quit; `--debug` also prints the plan and tool results):

```bash
.venv/bin/jdmc-agent agent
.venv/bin/jdmc-agent agent --model qwen3:30b --debug
```

Quick check that a model works end to end (8 fixed questions, crash check only, no scoring):

```bash
.venv/bin/jdmc-agent eval-smoke
```

Full offline evaluation on all 319 golden cases (agent plus judge; this takes a long time on a single machine):

```bash
.venv/bin/jdmc-agent eval-offline
```

There is no option to evaluate a subset of the golden set from the CLI; use `eval-smoke` for a fast check.

`python -m jdmc_customer_agent.cli.main` works the same as `jdmc-agent` if you prefer not to install the package (set `PYTHONPATH=src`).

## Docker and make

The `make` targets run the CLI inside a Python 3.13 container and reach Ollama on the host at `http://host.docker.internal:11434`.

```bash
make build
make help
make agent MODEL=gemma4:26b
make model-baseline MODEL=gemma4:26b
make check
```

`docker compose` reads an optional `.env` file; copy `.env.example` to start. The CLI itself does not read `.env` when run outside Docker. The trial server has no `make` target; run it with the local CLI (see [docs/usage.md](docs/usage.md)).

## Project layout

```text
agent/
  prompts/        planner, answer (system), refusal review and judge prompts
  config/         routing categories, tool descriptions, few-shot plans, retrieval settings
data/             fictional knowledge base (tenants, events, nearby facilities, store info)
eval/
  datasets/       golden_v001 (JSONL, CSV, manifest, working/hidden split, source catalog)
  baselines/      formal evaluation results (created by model-baseline; none are shipped)
  results/ reports/ embeddings/   run outputs and caches (not committed)
improvement/      self-improvement loop candidates and history (not committed)
src/jdmc_customer_agent/
  agent/          planner and runtime
  tools/          knowledge-base search tools
  providers/      Ollama client
  schemas/        Pydantic models for data, plans, traces and golden cases
  evaluation/     offline evaluator, fact checks, process checks, judge, baselines, results page
  online_eval/    embedding coverage, OOD calibration, golden-candidate generation
  improvement/    self-improvement loop
  trial/          staff trial server, log store and redaction
  cli/            command-line entry point (jdmc-agent)
  common/         settings from environment variables
tests/            unit and integration tests (no Ollama needed)
docs/             architecture, specification, usage, trial tester guide
```

## Documentation

- [docs/architecture.md](docs/architecture.md): components and data flow
- [docs/specification.md](docs/specification.md): tools, plan schema, data and golden-case schemas, scoring rules, run artifacts
- [docs/usage.md](docs/usage.md): every command, environment variables, evaluation, improvement loop, trial server, troubleshooting
- [docs/trial/stage1-guide.md](docs/trial/stage1-guide.md): tester guide for the staff trial (Japanese)
- [CONTRIBUTING.md](CONTRIBUTING.md)

No evaluation results are included in this repository. Run `make model-baseline MODEL=...` to produce your own.

## Limitations

- The knowledge base is a fixed snapshot. The agent's current date is fixed to 2026-11-01 (the snapshot date), and evaluation refuses to run with any other date.
- The judge is a small model and is sometimes wrong. The deterministic fact, clarification and refusal checks exist to catch the most common judge errors, but per-case traces in `results.jsonl` should be read before trusting a score.
- Some models are not fully reproducible even at temperature 0 and a fixed seed.

## License

MIT. See [LICENSE](LICENSE).
