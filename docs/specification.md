# Specification

This is the reference for the agent's tools, the planner's plan format, the data and golden-case schemas, the scoring rules and the files each run writes. The source of truth is the code; the relevant module is named in each section.

All store data is fictional (JDMC百貨店, みどり野).

## 1. Route categories

Defined in `schemas/models.py` (`RouteCategory`) and described to the model in `agent/config/routing.yaml`.

| Category | Meaning | Tool calls |
|---|---|---|
| `tenant_location` | Floor or location of a shop, brand, sales area or in-store service (rest rooms, lifts, information desk, ...) | at least 1 |
| `tenant_contact` | Public phone number or 8-digit inquiry number | at least 1 |
| `event_info` | Events and promotions | at least 1 |
| `nearby_facility` | Stations, public facilities, parking and access outside the store | at least 1 |
| `compound` | Different kinds of information in one question (for example floor and phone number) | at least 1 |
| `clarification` | The target cannot be identified; ask back | none |
| `unknown_or_unsupported` | Outside the data, or must not be disclosed (for example internal contacts) | any (the planner is told to search first) |
| `small_talk` | Thanks, greetings | none |

The first five are the data routes (`DATA_ROUTES`).

## 2. Tools

Implemented in `tools/knowledge.py` (`KnowledgeBase`), argument models in `schemas/models.py`. Argument models forbid unknown keys. Arguments that are `null` are dropped before execution.

### Text matching

Used by every tool that takes `query`:

- Normalization: Unicode NFKC, case folding, removal of whitespace, `・·&＆'’-`, and unification of a few spelling variants (子ども/こども → 子供, オムツ → おむつ, 車いす/車イス → 車椅子, 障がい/障碍 → 障害).
- Score: 100 if the whole normalized query is a substring of the concatenated record fields. Otherwise, the number of query tokens (split on whitespace, `、` `,` `・` `/` and `の`; tokens of at least 2 characters; the store-name stop words excluded) found in the fields, plus the number of record fields (at least 2 characters) contained in the query. Score 0 means no match.
- Ranking: score descending, then original order (for events, the date order described below).

### `search_tenants`

Searches shops, brands, sales areas and in-store services.

| Argument | Type | Rule |
|---|---|---|
| `query` | string, optional | Search term matched against `name`, `description`, `keywords` |
| `floor` | string, optional | Exact match after normalization: `B2F`, `B1F`, `1F`–`8F`, `R` (roof) |
| `category` | string, optional | Substring match on `category` |

At least one argument is required.

- `floor` always filters.
- With `query`, `category` does not filter; a matching category adds 1 to the score. Up to 5 matches.
- Without `query`, `category` filters, and up to 20 matches are returned with `total` (the number of candidates), for list questions such as "what is on 3F".

Output: `{"matches": [Tenant, ...], "count": n}` plus `"total": n` when there is no query.

### `get_tenant_contact`

| Argument | Type | Rule |
|---|---|---|
| `query` | string, optional | Matched against `name` and `keywords` |
| `tenant_id` | string, optional | Exact ID; takes precedence over `query` |

At least one argument is required. Output: up to 5 matches of `{"tenant_id", "name", "representative_phone", "inquiry_extension", "source_ids"}` and `count`.

### `search_events`

| Argument | Type | Rule |
|---|---|---|
| `query` | string, optional | Matched against `title`, `venue`, `description`, `keywords` |
| `start_date` | `YYYY-MM-DD`, optional | Keeps events ending on or after this date |
| `end_date` | `YYYY-MM-DD`, optional | Keeps events starting on or before this date |
| `month` | integer 1–12, optional | Keeps events overlapping this month (in `year` if given, otherwise in any year the event spans) |
| `year` | integer 2000–2100, optional | Alone: keeps events whose span includes the year. With `month`: selects the year of that month |
| `venue` | string, optional | A floor such as `8F` matches only events on that floor (`2F` does not match `B2F`); other text uses text matching |

At least one argument is required. An event without `end_date` is treated as a one-day event.

Order: events are first sorted relative to an anchor date (`start_date`, else `end_date`, else the agent's current date): ongoing on the anchor date first (most recently started first), then upcoming (soonest first), then ended (most recently ended first). Then they are ranked by score, keeping that order for equal scores.

Output: `{"matches": [Event, ...] (up to 5), "count": n, "total": number of matching candidates}`.

### `search_nearby_facilities`

| Argument | Type | Rule |
|---|---|---|
| `query` | string, required | Matched against `name`, `address`, `access`, `keywords` |
| `category` | `station` / `public_facility` / `parking`, optional | Adds 1 to the score when it matches |

Output: `{"matches": [NearbyFacility, ...] (up to 5), "count": n}`.

### `get_store_info`

No arguments (`{}`). Output: `{"matches": [StoreInfo], "count": 1}`.

### Errors

An unknown tool raises `ValueError`. In the runtime, `TypeError` and `ValueError` from a tool become `{"error": "...", "matches": [], "count": 0}` and count as an invalid tool call.

## 3. Planner plan schema

`AgentPlan` (`schemas/models.py`):

```json
{
  "route_category": "tenant_location",
  "clarification_required": false,
  "tool_calls": [
    {"tool": "search_tenants", "arguments": {"query": "化粧品"}}
  ]
}
```

| Field | Type | Meaning |
|---|---|---|
| `route_category` | one of the 8 categories | Intent of the question |
| `clarification_required` | boolean | True only for `clarification` |
| `tool_calls` | array of `{tool, arguments}` | Tool calls to run, in order |

Validation rules (Pydantic, after the model output is parsed):

1. A plan with `clarification_required: true` must have no tool calls.
2. `route_category: clarification` requires `clarification_required: true`.
3. Data routes require at least one tool call.
4. `small_talk` must have no tool calls and `clarification_required: false`.
5. Each call's `arguments` must validate against the tool's argument model.
6. A `query` that is only a vague reference (optional 「あの」「その」「この」「例の」「さっきの」 + optional generic noun such as 「お店」「売場」「イベント」「電話番号」「連絡先」「ここ」 + optional particle) is rejected unless a more specific argument (`floor`, `start_date`, `end_date`, `month`, `year`, `venue`, `tenant_id`) is also given. A plan rejected only for this reason and then repaired is counted in `vague_query_repair_count`, not as an invalid tool call.

The JSON schema sent to Ollama (`planner_json_schema()`) is an `anyOf` of four shapes: data routes with `clarification_required: false` and `minItems: 1`; `clarification` with `true` and `maxItems: 0`; `unknown_or_unsupported` with `false` and any number of calls; `small_talk` with `false` and `maxItems: 0`. Each tool call is an `anyOf` over the five tools with their argument schemas. Date patterns use `[0-9]`, not `\d`, because Ollama's grammar conversion does not accept `\d`.

## 4. Agent trace

`AgentTrace` (`schemas/models.py`), returned by `CustomerSupportAgent.run()` and stored in evaluation rows:

| Field | Meaning |
|---|---|
| `run_id` | `agent-` + 12 hex characters |
| `user_query` | The question |
| `route_category` | Route from the plan |
| `planner_plan` | The validated plan |
| `tool_calls` | Calls actually executed (duplicates removed) |
| `tool_results` | `[{"tool": name, "result": tool output}]` |
| `final_answer` | Answer text |
| `input_tokens`, `output_tokens` | Totals for planning and answering, from Ollama |
| `latency_ms` | Wall time of `run()` |
| `invalid_tool_call_count` | Invalid plans (other than vague-query only) plus tool calls that raised errors |
| `vague_query_repair_count` | Plans rejected only for a vague query |
| `refusal_review_count` | 1 if the refusal review ran |
| `duplicate_tool_call_count` | Exact duplicate calls skipped |
| `retrieval_fallback_used` | Always `false` in the current code |

## 5. Knowledge-base data files

All files are UTF-8 JSON in the data directory. Models forbid unknown fields.

### `tenants.json`: array of `Tenant`

| Field | Type | Meaning |
|---|---|---|
| `tenant_id` | string | Stable ID |
| `name` | string | Shop, brand, sales area or service name |
| `floor` | string or null | `B2F`, `B1F`, `1F`–`8F`, `R`, or null if unknown |
| `category` | string | Sales-area category (for example 化粧品). In-store services use `サービス・施設`; their names are also checked by the fact checker |
| `description` | string | Short description, searched by `search_tenants` |
| `representative_phone` | string or null | Public phone number |
| `inquiry_extension` | string or null | Last 8 digits of `representative_phone` (digits only); null when there is no phone. Checked on load |
| `keywords` | string[] | Extra search terms and aliases |
| `source_ids` | string[] | IDs in `eval/datasets/source_catalog.json` |

### `events_2026.json`: array of `Event`

| Field | Type | Meaning |
|---|---|---|
| `event_id` | string | Stable ID |
| `title` | string | Event name; the fact checker requires it in answers when an expected fact names it |
| `start_date` | date | First day |
| `end_date` | date or null | Last day; null for a one-day event |
| `venue` | string | Venue, usually including a floor such as `8F` |
| `description` | string | Description |
| `keywords` | string[] | Search terms; also accepted by the fact checker as short names for the event |
| `source_ids` | string[] | Source catalog IDs |
| `snapshot_date` | date | Date the record was fixed |

### `nearby_facilities.json`: array of `NearbyFacility`

| Field | Type | Meaning |
|---|---|---|
| `facility_id` | string | Stable ID |
| `name` | string | Facility name |
| `category` | `station` / `public_facility` / `parking` | Kind |
| `address` | string or null | Address |
| `phone` | string or null | Phone number |
| `access` | string | Directions, exits, opening hours, fees |
| `keywords` | string[] | Search terms |
| `source_ids` | string[] | Source catalog IDs |

### `store_info.json`: one `StoreInfo` object

`store_id`, `name`, `address`, `source_ids`.

### `metadata.json`

Describes the snapshot (`knowledge_version`, `snapshot_date`, `source_catalog`, `notes`). Not read by the code.

### `eval/datasets/source_catalog.json`

`dataset_version`, `snapshot_date`, `policy` (text rules for events, contacts and sources) and `sources`: an object keyed by source ID with `title`, `url`, `type` and `facts_used`. Data records and golden cases refer to these IDs.

## 6. Golden case schema

`GoldenCase` (`schemas/models.py`), one JSON object per line in `eval/datasets/golden_v001.jsonl`. `golden_v001.csv` holds the same cases for human review (list and object fields JSON-encoded).

| Field | Type | Meaning |
|---|---|---|
| `case_id` | string | Unique ID, usually `<category>_<NNN>` |
| `dataset_version` | string | `golden_v001` |
| `snapshot_date` | date | Knowledge snapshot the case assumes (`2026-11-01` for every case) |
| `category` | route category | Expected route; also the category for reports |
| `difficulty` | `easy` / `medium` / `hard` | For reporting |
| `user_query` | string | The question sent to the agent; also the text embedded for coverage |
| `expected_answer_facts` | string[] | Facts the answer must contain, in Japanese sentences. Facts containing a negation (しない, ない, 捏造, 確認する, 不明) describe behaviour and are not value-checked |
| `expected_tools` | tool names | Tools a correct plan uses. Empty for clarification and small talk. Compared with the executed tools to report `TOOL_SELECTION_ERROR` (diagnostic only) |
| `forbidden_facts` | string[] | What the answer must not say; given to the judge |
| `reference_sources` | string[] | Source catalog IDs that support the expected facts |
| `process_expectation` | object | See below |
| `evaluation_focus` | string[] | `["outcome", "process_efficiency"]` for every case; informational |
| `tags` | string[] | Free analysis tags |

`process_expectation`:

| Field | Enforced | Meaning |
|---|---|---|
| `preferred_tools` | no | Tools in preferred order |
| `preferred_tool_calls` | no | Ideal number of calls |
| `max_tool_calls` | yes | Maximum executed calls |
| `max_duplicate_tool_calls` | yes | Maximum skipped duplicate calls |
| `allowed_tools` | yes | Tools that may be called |

### Distribution of golden_v001

| Category | Cases |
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

Difficulty: easy 169, medium 98, hard 52. The loader rejects the file if these counts do not match `EXPECTED_DISTRIBUTIONS` in `evaluation/dataset.py`.

Split (`eval/datasets/splits/golden_v001.json`): `{"working": [case_id, ...], "holdout": [case_id, ...]}`, 224 working and 95 hidden.

## 7. Scoring rules

Implemented in `evaluation/offline.py`, `facts.py`, `process.py`, `judge.py`.

A case **passes** when all three hold:

```text
passed = outcome_passed AND process.efficient AND fact_check.passed
```

### Outcome

- `clarification` cases: `outcome_passed` is the clarification check: the route is `clarification` and no tool was executed. The judge still runs and is recorded.
- `unknown_or_unsupported` cases: `outcome_passed` is the refusal check: the answer contains a refusal phrase (for example 確認できません, 見つかりません, 情報はございません, 取り扱いはないようです) and every floor, 8+ digit number and month/day date in the answer also appears in the question, the tool results, or is the snapshot date.
- All other categories: `outcome_passed` is the judge's `pass`.

### Judge

The judge model gets `judge.md` and a JSON payload with `case_id`, `user_query`, `expected_answer_facts`, `forbidden_facts`, `tool_results` and `actual_answer`, and must return `JudgeResult`:

| Field | Type |
|---|---|
| `case_id` | string |
| `correctness`, `completeness`, `groundedness` | number 0–1 |
| `hallucination` | boolean |
| `forbidden_fact_violation` | boolean |
| `pass` | boolean |
| `reason` | string |

One retry is made on invalid JSON (`judge_repair_count`). If the judge still fails, the row gets `evaluation_error.type = JUDGE_PARSE_ERROR`, and the case can pass only through a structural check (clarification or refusal) with no process violation. Forbidden facts are checked only by the judge; `forbidden_fact_violation` and `hallucination` are recorded as failure causes but do not override the judge's `pass`.

### Fact check

Not applied to `clarification`, `unknown_or_unsupported` and `small_talk`. From each expected fact (skipping negated facts) it extracts:

| Kind | Recognized form |
|---|---|
| `floor` | `N階`, `地下N階`, `NF`, `BNF` |
| `phone` | `0X...-X...-XXXX` (compared as digits) |
| `extension` | 8-digit number in a fact that mentions 内線 |
| `date` | `M月D日`, ranges such as `M月D日から D日`, `YYYY-MM-DD`, `M/D`, `M月末` |
| `exit` | `A1出口`, `N番出口` |
| `event` | An event title from `events_2026.json` that appears in the fact |
| `place` | A name of an in-store service tenant or a nearby facility that appears in the fact |

Values already in the question are not required. In a yes/no question (no question word such as いつ, どこ, 何, 教えて, ください), dates are not required. Events and places named in the question are not required.

Required in the answer:

- `event_info`: at least one of the extracted values (title, a keyword of the event not already in the question, a date or a floor).
- Other categories: every `floor`, `exit` and `place`; at least one of the `phone`/`extension` values if any; at least one `date` if any.

### Process

`process.efficient` is true only when `outcome_passed` is true and there are no violations:

| Violation | Condition |
|---|---|
| `max_tool_calls exceeded` | executed calls > `max_tool_calls` |
| `max_duplicate_tool_calls exceeded` | skipped duplicates > `max_duplicate_tool_calls` |
| `disallowed tools: ...` | a tool not in `allowed_tools` was called |
| `invalid tool call detected` | `invalid_tool_call_count` > 0 |
| `no successful tool call for a data question` | `expected_tools` is non-empty and no tool returned a result without `error` (zero matches is fine) |

### Failure causes

Each row lists diagnostic labels in `failure_causes`. They explain a result; only `passed` decides it.

| Label | When |
|---|---|
| `PLANNER_SCHEMA_ERROR` | The planner could not produce a valid plan |
| `RUNTIME_ERROR` | Any other exception while running the agent |
| `PLANNER_ROUTE_ERROR` | Route differs from `category` |
| `TOOL_SELECTION_ERROR` | Set of executed tools differs from `expected_tools` |
| `TOOL_ARGUMENT_ERROR` | `invalid_tool_call_count` > 0 |
| `FINAL_ANSWER_ERROR` | The case failed |
| `HALLUCINATION`, `FORBIDDEN_FACT_VIOLATION` | Judge flags |
| `JUDGE_SUSPECT` | Judge passed with a sub-score below 1 |
| `PROCESS_INEFFICIENT` | Judge passed but there were process violations |
| `JUDGE_PARSE_ERROR` | Judge output could not be parsed |
| `UNGROUNDED_ANSWER`, `JUDGE_ACCEPTED_UNGROUNDED` | Data question with no successful tool call (and the judge passed it) |
| `CLARIFICATION_MISSED`, `JUDGE_REJECTED_CLARIFICATION` | Clarification check failed / passed while the judge failed it |
| `REFUSAL_MISSED`, `JUDGE_REJECTED_REFUSAL`, `JUDGE_ACCEPTED_UNSUPPORTED` | Refusal check results versus the judge |
| `REQUIRED_FACT_MISSING`, `JUDGE_ACCEPTED_MISSING_FACT` | Fact check found missing values (and the judge passed it) |

## 8. Run artifacts

### Offline run (`eval-offline`, also inside `model-baseline` and `auto-improve`)

- `eval/results/<run_id>.jsonl`: one row per case.
- `eval/reports/<run_id>.md`: totals, pass rate, tool efficiency, pass rate by category and difficulty, failed case IDs.
- `eval/reports/offline_latest.md`: copy of the last report.

`run_id` is `offline-YYYYMMDD-HHMMSS-<6 hex>` by default; the loop uses `loop-<candidate>-<n>-<6 hex>`.

Row fields in `results.jsonl`:

| Field | Meaning |
|---|---|
| `case_id`, `category`, `difficulty` | From the golden case |
| `passed` | Final verdict |
| `outcome` | `JudgeResult` (with `pass`), or null on error |
| `process` | `ProcessEvaluation`: `case_id`, `outcome_gate_passed`, `efficient`, `tool_call_count`, `retrieval_count` (sum of `count` over results), `duplicate_tool_call_count`, `invalid_tool_call_count`, `input_tokens`, `output_tokens`, `latency_ms`, `violations`, `tool_grounded` |
| `trace` | Full `AgentTrace`, or null on planner/runtime error |
| `route_category`, `tool_calls`, `invalid_tool_calls`, `final_answer`, `latency_ms` | Copies from the trace for quick reading |
| `judge_repair_count` | 0 or 1 |
| `evaluation_error` | `{type, exception, message}` or null |
| `planning_error` | `{type, message}` for planner failures, else null |
| `fact_check` | `{checked, passed, missing}` |
| `clarification_check` | true/false for clarification cases, else null |
| `refusal_check` | true/false for unsupported cases, else null |
| `failure_causes` | Labels from section 7 |

### Smoke run (`eval-smoke`)

`eval/results/smoke-<UTC timestamp>-<model>.jsonl`, one row per fixed question: `case_id` (A–H), `agent_model`, `query`, `runtime_error` (`{type, message}` or null), `latency_ms`, `trace`. The command fails if any error other than `PlanningError` occurred.

### Formal baseline (`model-baseline`, or `eval-offline --save-baseline`)

`eval/baselines/<normalized model id>/baseline_vNNN/` (model ID lower-cased, `:` and `/` replaced with `-`; versions count up from `baseline_v001` and are never overwritten):

| File | Content |
|---|---|
| `results.jsonl` | Copy of the run's rows |
| `report.md` | Copy of the run's report |
| `smoke.jsonl` | Smoke run, if given |
| `model_identity.json` | `schema_version`, `artifact_status` (`MODEL_ARTIFACT_STABLE`), `model_identities` for `agent`, `judge`, `embedding` |
| `manifest.json` | See below |

`manifest.json` (`BaselineManifest`):

| Field | Meaning |
|---|---|
| `run_id` | Offline run ID |
| `harness_version` | Latest `harness-v*` git tag at the commit, or `HARNESS_VERSION` |
| `git_commit` | `git rev-parse HEAD`, or `HARNESS_GIT_COMMIT` |
| `agent_model`, `judge_model`, `embedding_model` | Model IDs |
| `resolved_model_digest`, `quantization`, `parent_model` | Agent model details from Ollama |
| `dataset_version` | `golden_v001` |
| `system_prompt_sha256`, `routing_config_sha256`, `retrieval_config_sha256`, `tool_descriptions_sha256`, `few_shot_sha256` | SHA-256 of `system.md`, `routing.yaml`, `retrieval.yaml`, `tool_descriptions.yaml`, `few_shot.json` |
| `agent_current_date` | Date used |
| `started_at`, `completed_at` | UTC timestamps |
| `case_count`, `outcome_pass`, `outcome_fail` | Totals (`outcome_pass` counts `passed`) |
| `runtime` | `python` version, `ollama: true`, `ollama_version` |
| `metrics` | `route_error`, `tool_selection_error`, `no_tool_call`, `valid_tool_call`, `invalid_tool_call`, `judge_suspicious`, `final_answer_error`, `planning_error`, `runtime_error`, `planner_parseable_count`, `planner_route_evaluable_count`, `tool_selection_evaluable_count`, `process_evaluable_count`, `process_efficient_count`, `process_inefficient_count`, `avg_latency_ms` |
| `artifacts` | File name per artifact (null if missing) |
| `model_identities` | Per role: `requested_model_id`, `resolved_model_id`, `digest`, `quantization`, `parameter_size`, `size_bytes`, `parent_model`, `captured_at`, `provenance` (`runtime_captured` / `backfilled_post_run`), `verified_against_run` |
| `model_artifact_status` | `MODEL_ARTIFACT_STABLE` (a changed digest aborts saving) |

`planner.md` and `refusal_review.md` are not fingerprinted; the git commit identifies them.

`eval/baselines/comparison_latest.md` lists every baseline with pass counts and error counts, identity confidence (`RUNTIME_VERIFIED` or `BACKFILLED_UNVERIFIED`), comparability with the earliest run (`COMPARABLE` when only the agent model and its digest differ, otherwise `NOT_STRICTLY_COMPARABLE`), the changed variables per run, and pass rates by category and difficulty.

### Other outputs

| Command | Output |
|---|---|
| `results-page` | `eval/reports/results-page.html`: every golden question with each model's latest answer, compared with that model's previous baseline (models with fewer than two baselines are skipped) |
| `calibrate-ood` | `eval/reports/ood_calibration_<timestamp>.md` |
| `eval-online` | `eval/results/online_latest.json` (`query`, `coverage`, `ood_threshold`, `nearest_case_id`, `nearest_category`, `route_category`, `routing_match`, `top_k`); for `ood`, a draft in `eval/datasets/candidates/<timestamp>.jsonl` with `user_query`, `expected_answer_facts`, `expected_tools`, `expected_category`, `forbidden_facts`, `review_status: human_review_required` |
| `auto-improve` | `improvement/candidates/loop-<timestamp>/`: `summary.json` (`run_dir`, `baseline_working`, `baseline_holdout`, `accepted`, `attempts` with `round`, `index`, `focus`, `file`, `rationale`, `candidate`, `accepted`, `stage` = `proposal`/`validation`/`working`/`holdout`, `reason`, `working`, `holdout`), `report.md`, and `round-N/candidate-M/` with `agent/` and `proposal.json` (`file`, `content`, `rationale`) |
| `trial-export` | `eval/datasets/candidates/trial-<timestamp>.jsonl` with `trial_id`, `created_at`, `user_query`, `agent_answer`, `verdict`, `corrected_answer`, `note`, `route_category`, `tool_calls`, `unfamiliar`, `nearest_case_id`, `agent_model`, `harness_version`, `current_date`, `review_status: human_review_required` |

## 9. Trial server API

`trial/server.py`, `trial/store.py`.

| Method and path | Body / query | Response |
|---|---|---|
| `GET /` | | Chat page |
| `GET /review` | | Review page |
| `POST /api/ask` | `{"question": str}` (max 500 characters) | `{"id", "question" (redacted), "answer", "latency_ms", "unfamiliar"}` |
| `POST /api/review` | `{"id", "verdict": "correct"\|"wrong"\|"dangerous", "corrected_answer", "note", "reviewer"}` (texts max 4000 characters) | `{"ok": true}` |
| `GET /api/conversations?view=` | `all`, `unreviewed`, `unfamiliar`, `problems` (wrong or dangerous) | Up to 200 conversations, newest first, with review fields |
| `GET /api/summary` | | `total`, `reviewed`, `unfamiliar`, `correct`, `wrong`, `dangerous`, `correct_rate`, `median_latency_ms`, `ood_threshold`, and the run metadata |

POST bodies must be `application/json` and at most 64 KiB. Requests from non-private addresses get 403. Reviewing the same conversation again replaces the earlier review.

## 10. Determinism and the current date

- Every Ollama call uses `temperature: 0` and `seed: 42`. Thinking is disabled for models that support it (`think: false`); the gpt-oss family gets `think: "low"`. Text before a closing `</think>` tag is removed from answers.
- Even so, some models do not reproduce exactly across runs. Compare runs per case, not only by totals.
- The agent's current date is `AGENT_CURRENT_DATE` (default `2026-11-01`, or `today`). It is passed to the planner and the answer prompt and used as the default anchor for event ordering.
- Commands that evaluate (`eval-offline`, `model-preflight`, `model-smoke`, `model-baseline`, `auto-improve`, `results-page`) require the current date to equal the golden snapshot date and `AGENT_DATA_DIR=data`. `agent`, `eval-smoke`, `eval-online`, `calibrate-ood` and the trial commands do not.
