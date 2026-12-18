# Golden dataset (golden_v001)

319 evaluation cases for the JDMC百貨店 customer-service agent. JDMC百貨店 is a fictional department store; every store, brand, event, place, address and phone number in the cases, in `data/` and in `source_catalog.json` is fictional.

| File | Purpose |
|---|---|
| `golden_v001.jsonl` | Canonical cases (one JSON object per line) |
| `golden_v001.csv` | The same cases as CSV, for human review |
| `manifest.json` | Case and difficulty counts |
| `splits/golden_v001.json` | Working / hidden split for the improvement loop (224 / 95, deterministic, stratified by category) |
| `source_catalog.json` | Source IDs used by `reference_sources` and `data/*.json` (`.example` URLs) |
| `candidates/` | Golden candidates exported from the trial server (not committed) |

- Snapshot date: 2026-11-01. Evaluate with `AGENT_CURRENT_DATE=2026-11-01`; relative-time cases ("今週", "来月") depend on it.
- Difficulty: easy 169 / medium 98 / hard 52.

## Case distribution

| category | cases |
|---|---:|
| tenant_location | 101 |
| tenant_contact | 45 |
| event_info | 60 |
| nearby_facility | 47 |
| compound | 30 |
| clarification | 15 |
| unknown_or_unsupported | 20 |
| small_talk | 1 |
| **Total** | **319** |

## Core schema

- `case_id`: stable evaluation case ID
- `category`: primary intent category
- `difficulty`: easy / medium / hard
- `user_query`: input to the agent; also the text embedded for coverage checks
- `expected_answer_facts`: facts the answer must contain
- `expected_tools`: preferred tools in preferred order
- `forbidden_facts`: wrong-answer and hallucination guardrails
- `reference_sources`: IDs resolved through `source_catalog.json`
- `process_expectation`: preferred calls, maximum calls, duplicate-call limit, allowed tools
- `evaluation_focus`: outcome + process_efficiency
- `tags`: analysis tags

## Contact-number rule

Example: `03-0153-3769` → digits only `0301533769` → last 8 digits `01533769`.

The answer may give either the phone number or the derived 8-digit inquiry extension, as the case asks. The extension is not unique and must never be used as a key. Shops without a direct line are reached through the main number.

## Event-data rule

Events cover January 2026 to January 2027. No missing month is filled in by guessing.

## Process evaluation rule

Outcome correctness is the gate. A case that fails on outcome is never counted as an efficient run. Deterministic process signals: tool call count, retrieval count, duplicate tool calls, invalid tool calls. Latency and token counts are recorded as observations only.

## Coverage and routing

`user_query` is embedded with `qwen3-embedding:0.6b` (top_k 3). A live question whose top-1 similarity is below the calibrated threshold is flagged as unfamiliar (out of distribution).

## Adding cases

Every expected fact must be reachable from `data/`, and every `reference_sources` ID must exist in `source_catalog.json`. Keep all names fictional. After adding cases, update the expected counts in `src/jdmc_customer_agent/evaluation/dataset.py` and `manifest.json`, and split the new cases without moving existing ones.
