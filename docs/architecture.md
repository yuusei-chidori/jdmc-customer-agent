# Architecture

This document describes how the agent answers a question, how answers are evaluated, how the self-improvement loop works, and how the staff trial server is built. Exact schemas and rules are in [specification.md](specification.md); commands are in [usage.md](usage.md).

All store data is fictional (JDMC百貨店, みどり野).

## Overview

```mermaid
flowchart LR
    U[Customer question] --> P[Planner<br/>LLM, JSON schema output]
    P -->|AgentPlan| R[Runtime]
    R -->|tool calls| K[KnowledgeBase tools]
    K -->|matches| R
    R --> A[Answer generation<br/>LLM or fixed text]
    A --> T[AgentTrace]

    subgraph Agent files editable by the loop
      PR[agent/prompts/*.md]
      CF[agent/config/*]
    end
    PR -.-> P
    CF -.-> P
    PR -.-> A
    D[(data/*.json)] -.-> K
```

The agent is a two-step pipeline with one LLM (the agent model) used for both steps:

1. **Plan**: the planner asks the model for a JSON plan (`AgentPlan`) using Ollama structured output.
2. **Act and answer**: the runtime executes the plan's tool calls against the in-memory knowledge base, then asks the model to write the answer from the tool results only.

There is no free-form tool loop: the model plans once (with up to one repair and one refusal review), and the tools run once.

## Components

| Module | Responsibility |
|---|---|
| `agent/planner.py` | Builds the planner prompt, requests a schema-constrained plan, validates it, repairs once, reviews refusals |
| `agent/runtime.py` | `CustomerSupportAgent`: runs the plan, de-duplicates tool calls, generates the answer, returns an `AgentTrace` |
| `tools/knowledge.py` | `KnowledgeBase`: loads `data/*.json`, implements the five tools and the text-matching rules |
| `providers/ollama.py` | `OllamaProvider`: `/api/chat` (generation, structured output), `/api/embed`, `/api/tags`, `/api/show`, `/api/version` |
| `schemas/models.py` | Pydantic models: data records, tool arguments, `AgentPlan`, `AgentTrace`, `GoldenCase`, `JudgeResult`, `ProcessEvaluation` |
| `evaluation/` | Golden loading, offline evaluator, fact checks, process checks, LLM judge, formal baselines, comparison report, results page |
| `online_eval/` | Embedding-based coverage / out-of-distribution (OOD) detection, calibration report, golden-candidate generation |
| `improvement/` | Self-improvement loop (`loop.py`) and an older single-candidate harness (`harness.py`) |
| `trial/` | Staff trial HTTP server, SQLite log, personal-data redaction, static chat and review pages |
| `cli/main.py` | `jdmc-agent` command-line entry point |
| `common/settings.py` | `Settings` built from environment variables |

## Answering a question

```mermaid
sequenceDiagram
    participant Q as Question
    participant PL as Planner
    participant M as Agent model (Ollama)
    participant RT as Runtime
    participant KB as KnowledgeBase
    Q->>PL: user_query, current date
    PL->>M: planner.md + guide + date + question (JSON schema)
    M-->>PL: plan JSON
    alt plan invalid
        PL->>M: same request + error reason + invalid output
        M-->>PL: repaired plan (or PlanningError)
    end
    alt unknown_or_unsupported with no tool calls
        PL->>M: refusal_review.md (search first unless internal/private)
        M-->>PL: reviewed plan (kept only if valid)
    end
    PL-->>RT: AgentPlan
    loop each unique tool call
        RT->>KB: execute(tool, arguments)
        KB-->>RT: {matches, count, ...} or error
    end
    alt clarification
        RT-->>Q: fixed ask-back sentence
    else unknown_or_unsupported with no results
        RT-->>Q: fixed refusal sentence
    else small_talk
        RT->>M: system.md + question (short reply)
    else data routes
        RT->>M: system.md + date + question + tool results JSON
    end
```

### Planner

The planner prompt is assembled from:

- `agent/prompts/planner.md`: rules for routing and tool use.
- A guide generated from `agent/config/`:
  - `routing.yaml`: the route categories and their descriptions.
  - `tool_descriptions.yaml`: each tool's description and argument descriptions. On load, tool names must equal the implemented tools and every argument name must exist on the corresponding `KnowledgeBase` method.
  - `few_shot.json`: example questions with their plans. Each example plan is validated against `AgentPlan` on load.
- The current date (`基準日`) and the question.

The model is called with a JSON schema (`planner_json_schema()`) that encodes the allowed shapes per route (an `anyOf` of four plan shapes). The output is then validated again with Pydantic, which also applies rules the schema cannot express (for example rejecting vague search terms such as 「あのお店」). If validation fails, the planner retries once with the error reason and the invalid output. A second failure raises `PlanningError`.

If the plan is `unknown_or_unsupported` with no tool calls, the planner makes one extra call with `refusal_review.md`, which asks the model to search first unless the question is about internal or private information. If the reviewed plan is invalid, the original plan is kept. The trace records `refusal_review_count` (0 or 1).

### Runtime

`CustomerSupportAgent.run()`:

1. Gets the plan.
2. Executes each tool call in order. An exact duplicate call (same tool and arguments) is skipped and counted in `duplicate_tool_call_count`. A tool that raises `TypeError` or `ValueError` is recorded as `{"error": ..., "matches": [], "count": 0}` and counted as an invalid tool call.
3. Generates the answer:
   - `clarification`: a fixed sentence asking for the shop, brand, event or destination.
   - `unknown_or_unsupported` with no tool results: a fixed sentence saying the information cannot be provided.
   - `small_talk`: a short model reply that gives no store information.
   - Otherwise: the model writes the answer from `system.md`, the date, the question and the tool results as JSON. When every tool returned nothing, extra guidance tells the model to say it searched and found nothing instead of asking back.
4. Returns an `AgentTrace` with the plan, executed calls, results, answer, token counts, latency and repair/review counters.

### Knowledge base and search

`KnowledgeBase` loads these files from the data directory (`AGENT_DATA_DIR`, default `data/`):

| File | Model | Content |
|---|---|---|
| `tenants.json` | `Tenant` | Shops, brands, sales areas and in-store services (floor, category, phone, 8-digit inquiry number) |
| `events_2026.json` | `Event` | Events with start/end dates and venue |
| `nearby_facilities.json` | `NearbyFacility` | Stations, public facilities and parking outside the store |
| `store_info.json` | `StoreInfo` | Store name and address |

`metadata.json` describes the snapshot and is not read by the code. On load, each tenant's `inquiry_extension` must equal the last 8 digits of its `representative_phone` (or be `null`), otherwise loading fails.

Search is plain text matching, not embeddings. Both the query and the record fields are normalized (NFKC, case-folded, spaces and some punctuation removed, a few spelling variants unified such as 子ども/子供). A query that appears whole in a record scores highest; otherwise the score counts matching query tokens and record keywords contained in the query. Results are ranked by score, then by file order. Details per tool are in the specification.

## Evaluation pipeline

```mermaid
flowchart TB
    G[(golden_v001.jsonl<br/>319 cases)] --> C{date = 2026-11-01<br/>and data dir = data?}
    C -- no --> X[refuse to run]
    C -- yes --> L[for each case]
    L --> AG[Agent.run]
    AG -->|PlanningError / exception| E[error row: fail]
    AG --> F[FactChecker<br/>floors, phones, dates, exits, events, places]
    AG --> S[Structural checks<br/>clarification / refusal]
    AG --> J[LLM judge<br/>judge.md, JudgeResult schema]
    S --> O[outcome = structural result if any,<br/>otherwise judge pass]
    J --> O
    O --> PR[Process checks<br/>tool limits, duplicates, allowed tools,<br/>invalid calls, grounding]
    F --> PASS[passed = outcome AND efficient AND facts]
    PR --> PASS
    PASS --> RJ[eval/results/RUN.jsonl]
    PASS --> RM[eval/reports/RUN.md]
```

- **Golden set**: `eval/datasets/golden_v001.jsonl`, 319 cases across 8 categories, all with snapshot date 2026-11-01. Loading checks the category and difficulty distribution recorded in `evaluation/dataset.py` and rejects duplicate case IDs.
- **Date rule**: evaluation commands refuse to run unless `AGENT_CURRENT_DATE` equals the golden snapshot date and `AGENT_DATA_DIR` is `data`.
- **Deterministic checks** (`facts.py`, `offline.py`, `process.py`):
  - The fact checker extracts checkable values (floors, phone numbers, inquiry numbers, dates, station exits, event titles, place names) from `expected_answer_facts` and requires them in the answer.
  - Clarification cases pass only if the agent chose the clarification route and called no tool.
  - Unsupported cases pass only if the answer refuses and states no floor, number or date that is not in the question, the tool results or the snapshot date.
  - Process checks enforce the case's `process_expectation`.
- **LLM judge** (`judge.py`): the judge model receives the question, expected facts, forbidden facts, tool results and answer, and returns `JudgeResult` JSON. It is retried once on invalid JSON. Its `pass` is used for the outcome except where a structural check applies.
- **Outputs**: per-run JSONL and Markdown report, rewritten after every case so a long run can be inspected while it runs.

### Formal baselines

`model-baseline` wraps an offline run with identity and configuration capture:

1. **Preflight**: reads model identity (digest, quantization, size) for the agent, judge and embedding models from Ollama, checks the golden set and prints the next baseline directory.
2. **Smoke**: 8 fixed questions; stops if anything other than a planning error crashes.
3. **Offline evaluation** on all golden cases.
4. **Postflight**: reads model identities again; if any digest changed during the run, the baseline is not saved.
5. **Save** to `eval/baselines/<model>/baseline_vNNN/` (never overwritten) with `manifest.json`, `results.jsonl`, `report.md`, `smoke.jsonl` and `model_identity.json`.
6. **Compare**: rewrites `eval/baselines/comparison_latest.md`.

The manifest records SHA-256 fingerprints of `agent/prompts/system.md`, `agent/config/routing.yaml`, `retrieval.yaml`, `tool_descriptions.yaml` and `few_shot.json`, the git commit and `harness-v*` tag if available, the Ollama version, the dataset version and the current date. The comparison report marks a run `COMPARABLE` with the first (reference) run only when the agent model and its digest are the only changed variables.

## Self-improvement loop

```mermaid
flowchart TB
    B[Evaluate current agent/ on working + hidden] --> FS[Summarize working-set failures]
    FS --> PZ[Proposer model rewrites one editable file]
    PZ --> BC[Copy agent/ into candidate dir, apply edit]
    BC --> V{Validate:<br/>config loads, prompts not empty,<br/>no new knowledge-base names,<br/>no copied hidden questions}
    V -- fail --> RJ[reject]
    V -- ok --> W{Working set:<br/>more passes and at most 1 new failure?}
    W -- no --> RJ
    W -- yes --> H{Hidden set:<br/>no fewer passes?}
    H -- no --> RJ
    H -- yes --> AC[accept: becomes the base for the next round]
    RJ --> N[next candidate]
```

- **Split**: `eval/datasets/splits/golden_v001.json` assigns each case to `working` (224) or `holdout` (95, the hidden set). The split is made per category by hashing case IDs, with about 30% hidden. `golden-split` will not overwrite an existing split.
- **Editable files**: the proposer may rewrite exactly one of
  `agent/prompts/planner.md`, `agent/prompts/refusal_review.md`, `agent/prompts/system.md`, `agent/config/few_shot.json`, `agent/config/tool_descriptions.yaml`, `agent/config/routing.yaml`.
  It cannot touch `data/`, `eval/`, Python code or `judge.md`. The loop fails if any `.py` file under `src/` or `tests/` changes during the run.
- **Information the proposer sees**: the current editable files, up to 25 working-set failures (question, failure causes, route, tool calls, result counts, first 200 characters of the answer, missing values; not the expected-fact text), previously rejected ideas, and one failure to focus on (rotated per candidate).
- **Output**: `improvement/candidates/loop-<timestamp>/` with one directory per candidate (`agent/` copy and `proposal.json`), `summary.json` and `report.md`.
- **Promotion is manual**: accepted candidates are not copied into `agent/`. A person reviews the report and the diff, copies the file, and runs a formal evaluation.

## Online coverage and OOD detection

`online_eval/coverage.py` embeds golden questions and new questions with the embedding model (with a fixed instruction prefix), caches golden embeddings in `eval/embeddings/golden_v001.json`, and returns the top-k most similar golden cases. With a threshold set, a question whose top-1 similarity is below the threshold is `ood`; otherwise `known`. `calibrate-ood` reports the distribution of nearest-neighbour similarities between golden cases to help choose a threshold; it never sets one.

## Staff trial server

```mermaid
flowchart LR
    B[Browser on loopback or private network] -->|GET / , /review| S[trial-server<br/>ThreadingHTTPServer]
    B -->|POST /api/ask| S
    S --> RD[Redactor: mask phones and emails]
    RD --> AG[Agent.run, one at a time]
    AG --> CV[Coverage: nearest golden case]
    CV --> DB[(trial-logs/trial.sqlite3)]
    B -->|POST /api/review| S --> DB
    DB -->|trial-export| EX[eval/datasets/candidates/trial-*.jsonl]
```

- Standard library HTTP server serving `trial/static/chat.html` at `/` and `review.html` at `/review`.
- **Network restriction**: requests are answered only from loopback and private addresses; the server refuses to bind to a public IP address.
- **Redaction**: before a question reaches the agent or the log, phone-number-like strings (10–11 digits) and email addresses are replaced with `[電話番号]` and `[メール]`. Phone numbers that appear in the store's own data files are kept. Review texts are redacted the same way.
- **Unfamiliar questions**: each question is compared to the golden set with the embedding model; similarity below `OOD_THRESHOLD` (or 0.65 if unset) marks it unfamiliar so reviewers can find new question types.
- **Log**: SQLite tables `conversations` and `reviews`. Records older than `TRIAL_RETENTION_DAYS` (default 90) are deleted at startup and every hour while running, or with `trial-purge`.
- **Export**: `trial-export` writes reviewed conversations as golden candidates for a person to turn into golden cases.
- The trial may use the real date (`AGENT_CURRENT_DATE=today`) and another data directory (`AGENT_DATA_DIR`); evaluation may not.

## Configuration

Settings come from environment variables only (`common/settings.py`); `docker compose` additionally reads `.env`. The project root is the current working directory.

| Variable | Default | Used for |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | Must be `ollama` |
| `EMBEDDING_PROVIDER` | `ollama` | Must be `ollama` |
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Ollama server; set `http://localhost:11434` outside Docker |
| `OLLAMA_TIMEOUT_SECONDS` | `300` | HTTP timeout per Ollama request |
| `AGENT_MODEL` | `gemma4:26b` | Agent model; `--model` overrides it. Must not contain spaces |
| `JUDGE_MODEL` | `qwen3:1.7b` | LLM judge |
| `IMPROVER_MODEL` | `gpt-oss:20b` | Proposer in `auto-improve` |
| `GOLDEN_GENERATOR_MODEL` | `qwen3:1.7b` | Golden-candidate drafts (`eval-online`), proposals in the older `improve` command |
| `EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | Coverage / OOD embeddings |
| `EMBEDDING_DIMENSIONS` | `1024` | Expected embedding length (checked) |
| `ONLINE_TOP_K` | `3` | Top-k for `eval-online` |
| `OOD_THRESHOLD` | unset | Similarity threshold for `ood`; the trial server uses 0.65 when unset |
| `AGENT_CURRENT_DATE` | `2026-11-01` | Agent's current date (`YYYY-MM-DD` or `today`) |
| `AGENT_DATA_DIR` | `data` | Knowledge-base directory, relative to the root |
| `TRIAL_LOG_DIR` | `trial-logs` | Trial log directory, relative to the root |
| `TRIAL_RETENTION_DAYS` | `90` | Trial log retention |
| `HARNESS_GIT_COMMIT`, `HARNESS_VERSION` | unset | Fallbacks for the manifest when `git` is not available (set by `make` for Docker runs) |

Generation is deterministic where the model allows: every Ollama call uses `temperature=0` and `seed=42`. For models with the `thinking` capability, thinking is turned off (`think: false`), except the gpt-oss family, which gets `think: "low"` because it cannot be turned off.
