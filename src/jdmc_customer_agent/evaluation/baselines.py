from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import unicodedata
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

COMPARISON_FIELDS = (
    "dataset_version",
    "harness_version",
    "system_prompt_sha256",
    "routing_config_sha256",
    "retrieval_config_sha256",
    "tool_descriptions_sha256",
    "few_shot_sha256",
    "judge_model",
    "embedding_model",
)

MODEL_ARTIFACT_STABLE = "MODEL_ARTIFACT_STABLE"
MODEL_ARTIFACT_CHANGED_DURING_RUN = "MODEL_ARTIFACT_CHANGED_DURING_RUN"


class ModelIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_model_id: str
    resolved_model_id: str
    digest: str | None
    quantization: str | None
    parameter_size: str | None
    size_bytes: int | None
    parent_model: str | None
    captured_at: str | None
    provenance: Literal["runtime_captured", "backfilled_post_run"]
    verified_against_run: bool


class ModelIdentitySidecar(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    artifact_status: str
    model_identities: dict[str, ModelIdentity]


class BaselineRuntime(BaseModel):
    model_config = ConfigDict(extra="allow")
    python: str | None
    ollama: bool
    ollama_version: str | None = None


class BaselineMetrics(BaseModel):
    model_config = ConfigDict(extra="allow")
    route_error: int
    no_tool_call: int
    valid_tool_call: int
    judge_suspicious: int
    avg_latency_ms: float
    tool_selection_error: int | None = None
    invalid_tool_call: int | None = None
    final_answer_error: int | None = None
    planning_error: int | None = None
    runtime_error: int | None = None
    planner_parseable_count: int | None = None
    planner_route_evaluable_count: int | None = None
    tool_selection_evaluable_count: int | None = None
    process_evaluable_count: int | None = None
    process_efficient_count: int | None = None
    process_inefficient_count: int | None = None


class BaselineManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    harness_version: str | None
    git_commit: str | None
    agent_model: str
    resolved_model_digest: str | None = None
    quantization: str | None = None
    parent_model: str | None = None
    judge_model: str
    embedding_model: str
    dataset_version: str
    system_prompt_sha256: str | None
    routing_config_sha256: str | None
    retrieval_config_sha256: str | None
    tool_descriptions_sha256: str | None
    few_shot_sha256: str | None
    agent_current_date: str
    started_at: str | None
    completed_at: str | None
    case_count: int = Field(ge=0)
    outcome_pass: int = Field(ge=0)
    outcome_fail: int = Field(ge=0)
    runtime: BaselineRuntime
    metrics: BaselineMetrics
    artifacts: dict[str, str | None]
    model_identities: dict[str, ModelIdentity] | None = None
    model_artifact_status: str | None = None


def verify_model_identity_stability(
    before: dict[str, ModelIdentity], after: dict[str, ModelIdentity]
) -> str:
    roles = {"agent", "judge", "embedding"}
    if set(before) != roles or set(after) != roles:
        raise ValueError("Agent/Judge/EmbeddingのModel Identityが必要です")
    stable = all(
        before[role].digest == after[role].digest
        and before[role].resolved_model_id == after[role].resolved_model_id
        for role in roles
    )
    return MODEL_ARTIFACT_STABLE if stable else MODEL_ARTIFACT_CHANGED_DURING_RUN


def artifact_identity_confidence(manifest: BaselineManifest) -> str:
    identities = manifest.model_identities
    if identities and set(identities) == {"agent", "judge", "embedding"} and all(
        identity.provenance == "runtime_captured" and identity.verified_against_run
        for identity in identities.values()
    ):
        return "RUNTIME_VERIFIED"
    return "BACKFILLED_UNVERIFIED"


def normalize_model_id(model_id: str) -> str:
    value = unicodedata.normalize("NFKC", model_id).strip().casefold()
    value = re.sub(r"[:/\\\s]+", "-", value)
    value = re.sub(r"[^a-z0-9._-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-.")
    if not value:
        raise ValueError("Model IDをfilesystem名へ正規化できません")
    return value


def file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(root: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *arguments],
            cwd=root,
            text=True,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def get_git_commit(root: Path) -> str | None:
    return _git(root, "rev-parse", "HEAD") or os.getenv("HARNESS_GIT_COMMIT")


def get_harness_version(root: Path, commit: str | None = None) -> str | None:
    target = commit or "HEAD"
    tags = _git(root, "tag", "--points-at", target)
    if tags:
        versions = sorted(tag for tag in tags.splitlines() if tag.startswith("harness-v"))
        if versions:
            return versions[-1]
    return (
        _git(root, "describe", "--tags", "--match", "harness-v*", "--abbrev=0", target)
        or os.getenv("HARNESS_VERSION")
    )


def generate_run_id(
    agent_model: str,
    dataset_version: str,
    now: datetime | None = None,
) -> str:
    moment = now or datetime.now(UTC)
    timestamp = moment.strftime("%Y%m%dT%H%M%S%f")
    dataset = normalize_model_id(dataset_version.replace("_", "-"))
    return f"{timestamp}_{normalize_model_id(agent_model)}_{dataset}_{uuid.uuid4().hex[:8]}"


def config_fingerprints(root: Path) -> dict[str, str | None]:
    return {
        "system_prompt_sha256": file_sha256(root / "agent" / "prompts" / "system.md"),
        "routing_config_sha256": file_sha256(root / "agent" / "config" / "routing.yaml"),
        "retrieval_config_sha256": file_sha256(
            root / "agent" / "config" / "retrieval.yaml"
        ),
        "tool_descriptions_sha256": file_sha256(
            root / "agent" / "config" / "tool_descriptions.yaml"
        ),
        "few_shot_sha256": file_sha256(root / "agent" / "config" / "few_shot.json"),
    }


def next_baseline_version(model_directory: Path) -> str:
    versions = []
    if model_directory.is_dir():
        for path in model_directory.iterdir():
            match = re.fullmatch(r"baseline_v(\d{3})", path.name)
            if path.is_dir() and match:
                versions.append(int(match.group(1)))
    return f"baseline_v{max(versions, default=0) + 1:03d}"


def save_baseline(
    baselines_dir: Path,
    manifest: BaselineManifest,
    artifacts: dict[str, Path | None],
    version: str | None = None,
) -> Path:
    model_directory = baselines_dir / normalize_model_id(manifest.agent_model)
    baseline_version = version or next_baseline_version(model_directory)
    if not re.fullmatch(r"baseline_v\d{3}", baseline_version):
        raise ValueError("Baseline versionはbaseline_vNNN形式で指定してください")
    destination = model_directory / baseline_version
    try:
        destination.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FileExistsError(f"正式Baselineは上書きできません: {destination}") from exc
    try:
        copied: dict[str, str | None] = {}
        for name, source in artifacts.items():
            if source is None or not source.is_file():
                copied[name] = None
                continue
            target = destination / name
            shutil.copy2(source, target)
            copied[name] = name
        if manifest.model_identities:
            identity_name = "model_identity.json"
            identity = ModelIdentitySidecar(
                artifact_status=manifest.model_artifact_status or MODEL_ARTIFACT_STABLE,
                model_identities=manifest.model_identities,
            )
            (destination / identity_name).write_text(
                json.dumps(identity.model_dump(mode="json"), ensure_ascii=False, indent=2)
                + "\n",
                encoding="utf-8",
            )
            copied[identity_name] = identity_name
        stored = manifest.model_copy(update={"artifacts": copied})
        (destination / "manifest.json").write_text(
            json.dumps(stored.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:
        shutil.rmtree(destination)
        raise
    return destination


def summarize_rows(
    cases: list[Any], rows: list[dict[str, Any]]
) -> tuple[BaselineMetrics, dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    cases_by_id = {str(case.case_id): case for case in cases}
    route_error = 0
    tool_selection_error = 0
    no_tool_call = 0
    valid_tool_call = 0
    invalid_tool_call = 0
    judge_suspicious = 0
    latency_total = 0.0
    trace_count = 0
    planner_parseable_count = 0
    process_evaluable_count = 0
    process_efficient_count = 0
    category: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "fail": 0})
    difficulty: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "fail": 0})
    for row in rows:
        passed = bool(row["passed"])
        bucket = "pass" if passed else "fail"
        category[str(row["category"])][bucket] += 1
        difficulty[str(row["difficulty"])][bucket] += 1
        trace = row.get("trace")
        case = cases_by_id.get(str(row["case_id"]))
        process = row.get("process") or {}
        if bool(process.get("outcome_gate_passed")):
            process_evaluable_count += 1
            if bool(process.get("efficient")):
                process_efficient_count += 1
        if not isinstance(trace, dict) or case is None:
            no_tool_call += 1
            latency_total += float(row.get("latency_ms", 0))
            trace_count += 1
            continue
        planner_parseable_count += 1
        if trace.get("route_category") != case.category:
            route_error += 1
        calls = trace.get("tool_calls") or []
        actual_tools = {str(call.get("tool")) for call in calls}
        if actual_tools != set(case.expected_tools):
            tool_selection_error += 1
        if not calls:
            no_tool_call += 1
        invalid = int(trace.get("invalid_tool_call_count", 0))
        if invalid:
            invalid_tool_call += 1
        if calls and not invalid and any(
            not item.get("result", {}).get("error")
            for item in trace.get("tool_results") or []
            if isinstance(item, dict) and isinstance(item.get("result"), dict)
        ):
            valid_tool_call += 1
        latency_total += float(trace.get("latency_ms", 0))
        trace_count += 1
        outcome = row.get("outcome")
        if isinstance(outcome, dict) and bool(outcome.get("pass")) and (
            float(outcome.get("correctness", 0)) < 1
            or float(outcome.get("completeness", 0)) < 1
            or float(outcome.get("groundedness", 0)) < 1
        ):
            judge_suspicious += 1
    metrics = BaselineMetrics(
        route_error=route_error,
        tool_selection_error=tool_selection_error,
        no_tool_call=no_tool_call,
        valid_tool_call=valid_tool_call,
        invalid_tool_call=invalid_tool_call,
        judge_suspicious=judge_suspicious,
        final_answer_error=sum(not bool(row["passed"]) for row in rows),
        planning_error=sum(
            bool(row.get("planning_error"))
            or "PLANNER_SCHEMA_ERROR" in (row.get("failure_causes") or [])
            for row in rows
        ),
        runtime_error=sum(
            (row.get("evaluation_error") or {}).get("type") == "RUNTIME_ERROR"
            for row in rows
        ),
        planner_parseable_count=planner_parseable_count,
        planner_route_evaluable_count=planner_parseable_count,
        tool_selection_evaluable_count=planner_parseable_count,
        process_evaluable_count=process_evaluable_count,
        process_efficient_count=process_efficient_count,
        process_inefficient_count=process_evaluable_count - process_efficient_count,
        avg_latency_ms=latency_total / trace_count if trace_count else 0,
    )
    return metrics, dict(category), dict(difficulty)


def create_offline_manifest(
    root: Path,
    *,
    agent_model: str,
    judge_model: str,
    embedding_model: str,
    agent_current_date: str,
    dataset_version: str,
    run_id: str,
    cases: list[Any],
    rows: list[dict[str, Any]],
    started_at: str,
    completed_at: str,
    model_metadata: dict[str, str | int | bool | None] | None = None,
    model_identities: dict[str, ModelIdentity] | None = None,
    model_artifact_status: str | None = None,
    ollama_version: str | None = None,
) -> BaselineManifest:
    metrics, _, _ = summarize_rows(cases, rows)
    passed = sum(bool(row["passed"]) for row in rows)
    commit = get_git_commit(root)
    metadata = model_metadata or {}

    def optional_string(key: str) -> str | None:
        value = metadata.get(key)
        return str(value) if value is not None else None

    return BaselineManifest(
        run_id=run_id,
        harness_version=get_harness_version(root, commit),
        git_commit=commit,
        agent_model=agent_model,
        resolved_model_digest=optional_string("resolved_model_digest"),
        quantization=optional_string("quantization"),
        parent_model=optional_string("parent_model"),
        judge_model=judge_model,
        embedding_model=embedding_model,
        dataset_version=dataset_version,
        **config_fingerprints(root),
        agent_current_date=agent_current_date,
        started_at=started_at,
        completed_at=completed_at,
        case_count=len(rows),
        outcome_pass=passed,
        outcome_fail=len(rows) - passed,
        runtime=BaselineRuntime(
            python=platform.python_version(), ollama=True, ollama_version=ollama_version
        ),
        metrics=metrics,
        artifacts={},
        model_identities=model_identities,
        model_artifact_status=model_artifact_status,
    )


def write_identity_sidecar(
    baseline_dir: Path, sidecar: ModelIdentitySidecar
) -> Path:
    path = baseline_dir / "model_identity.json"
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(
                json.dumps(sidecar.model_dump(mode="json"), ensure_ascii=False, indent=2)
                + "\n"
            )
    except FileExistsError as exc:
        raise FileExistsError(f"Model Identity sidecarは上書きできません: {path}") from exc
    return path


def load_manifests(baselines_dir: Path) -> list[tuple[Path, BaselineManifest]]:
    manifests = []
    for path in sorted(baselines_dir.glob("*/baseline_v*/manifest.json")):
        manifest = BaselineManifest.model_validate_json(path.read_text())
        sidecar_path = path.parent / "model_identity.json"
        if manifest.model_identities is None and sidecar_path.is_file():
            sidecar = ModelIdentitySidecar.model_validate_json(sidecar_path.read_text())
            manifest = manifest.model_copy(
                update={
                    "model_identities": sidecar.model_identities,
                    "model_artifact_status": sidecar.artifact_status,
                }
            )
        manifests.append((path, manifest))
    return sorted(manifests, key=lambda item: item[1].started_at or "")


def changed_variables(
    reference: BaselineManifest, candidate: BaselineManifest
) -> list[str]:
    fields = ["agent_model", *COMPARISON_FIELDS]
    changed = [
        field
        for field in fields
        if getattr(reference, field) != getattr(candidate, field)
    ]
    for role in ("agent", "judge", "embedding"):
        reference_identity = (reference.model_identities or {}).get(role)
        candidate_identity = (candidate.model_identities or {}).get(role)
        reference_digest = reference_identity.digest if reference_identity else None
        candidate_digest = candidate_identity.digest if candidate_identity else None
        if reference_digest != candidate_digest:
            changed.append(f"{role}_digest")
    return changed


def comparison_status(
    reference: BaselineManifest, candidate: BaselineManifest
) -> str:
    changed = set(changed_variables(reference, candidate))
    return (
        "COMPARABLE"
        if changed <= {"agent_model", "agent_digest"}
        else "NOT_STRICTLY_COMPARABLE"
    )


def comparison_report(baselines_dir: Path) -> str:
    manifests = load_manifests(baselines_dir)
    if not manifests:
        raise FileNotFoundError(f"正式Baseline manifestがありません: {baselines_dir}")
    reference = manifests[0][1]
    lines = [
        "# Model Baseline Comparison",
        "",
        f"Reference run: `{reference.run_id}`",
        "",
        "| Model | Baseline | Outcome PASS | PASS Rate | Planner Schema Error | "
        "Planner Route Error | Tool Selection Error | No Tool Call | Valid Tool Call | "
        "Invalid Tool Call | Tool Executed | Data Found | Fact Missing | "
        "Final Answer Error | Runtime Error | Judge Suspicious | Avg Latency | "
        "Identity Confidence | Comparability |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    changes: dict[str, list[str]] = defaultdict(list)
    category_results: dict[str, dict[str, dict[str, int]]] = {}
    difficulty_results: dict[str, dict[str, dict[str, int]]] = {}
    for path, manifest in manifests:
        artifact = manifest.artifacts.get("results.jsonl")
        rows: list[dict[str, Any]] = []
        if artifact:
            result_path = path.parent / artifact
            if result_path.is_file():
                rows = [
                    json.loads(line)
                    for line in result_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
        tool_selection_error = manifest.metrics.tool_selection_error
        if tool_selection_error is None:
            tool_selection_error = _count_failure_cause(rows, "TOOL_SELECTION_ERROR")
        invalid_tool_call = manifest.metrics.invalid_tool_call
        if invalid_tool_call is None:
            invalid_tool_call = sum(
                bool((row.get("trace") or {}).get("invalid_tool_call_count"))
                for row in rows
            )
        final_answer_error = manifest.metrics.final_answer_error
        if final_answer_error is None:
            final_answer_error = _count_failure_cause(rows, "FINAL_ANSWER_ERROR")
        planning_error = manifest.metrics.planning_error
        if planning_error is None:
            planning_error = _count_failure_cause(rows, "PLANNER_SCHEMA_ERROR")
        runtime_error = manifest.metrics.runtime_error
        if runtime_error is None:
            runtime_error = _count_failure_cause(rows, "RUNTIME_ERROR")
        parseable = manifest.metrics.planner_parseable_count
        if parseable is None:
            parseable = sum(isinstance(row.get("trace"), dict) for row in rows)
        route_evaluable = manifest.metrics.planner_route_evaluable_count
        if route_evaluable is None:
            route_evaluable = parseable
        tool_evaluable = manifest.metrics.tool_selection_evaluable_count
        if tool_evaluable is None:
            tool_evaluable = parseable
        rate = manifest.outcome_pass / manifest.case_count if manifest.case_count else 0
        status = comparison_status(reference, manifest)
        tool_executed, data_found = _tool_execution_counts(rows)
        # 事実照合はharness-v0.3.0から。それ以前のRunには記録がない
        fact_missing = (
            str(_count_failure_cause(rows, "REQUIRED_FACT_MISSING"))
            if any("fact_check" in row for row in rows)
            else "—"
        )
        lines.append(
            f"| {manifest.agent_model} | {path.parent.name} | {manifest.outcome_pass} | "
            f"{rate:.1%} | {planning_error} | "
            f"{_error_rate(manifest.metrics.route_error, route_evaluable)} | "
            f"{_error_rate(tool_selection_error, tool_evaluable)} | "
            f"{manifest.metrics.no_tool_call} | {manifest.metrics.valid_tool_call} | "
            f"{invalid_tool_call} | {tool_executed} | {data_found} | {fact_missing} | "
            f"{final_answer_error} | {runtime_error} | "
            f"{manifest.metrics.judge_suspicious} | "
            f"{manifest.metrics.avg_latency_ms:.1f} ms | "
            f"{artifact_identity_confidence(manifest)} | {status} |"
        )
        changes[manifest.run_id] = changed_variables(reference, manifest)
        # 同じModelに複数Baselineがあるため、Run単位で集計する
        category_results[manifest.run_id] = _outcome_breakdown(rows, "category")
        difficulty_results[manifest.run_id] = _outcome_breakdown(rows, "difficulty")
    lines += ["", "## Changed variables", ""]
    for run_id, fields in changes.items():
        rendered = ", ".join(fields) if fields else "none (reference)"
        lines.append(f"- `{run_id}`: {rendered}")
    lines += [
        "",
        "A run is COMPARABLE only when the agent model is the sole changed variable.",
        "Judge-model experiments must be evaluated separately.",
        "",
    ]
    lines += _breakdown_report("Category", manifests, category_results)
    lines += _breakdown_report("Difficulty", manifests, difficulty_results)
    lines += _metric_denominator_report(manifests)
    return "\n".join(lines)


def _error_rate(errors: int, evaluable: int) -> str:
    rate = errors / evaluable if evaluable else 0
    return f"{errors}/{evaluable} ({rate:.1%})"


def _metric_denominator_report(
    manifests: list[tuple[Path, BaselineManifest]],
) -> list[str]:
    lines = [
        "## Metric Denominators",
        "",
        "| Model | Planner Parseable | Route Evaluable | Tool Selection Evaluable | "
        "Process Evaluable | Process Efficient | Process Inefficient |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for path, manifest in manifests:
        artifact = manifest.artifacts.get("results.jsonl")
        rows: list[dict[str, Any]] = []
        if artifact and (path.parent / artifact).is_file():
            rows = [
                json.loads(line)
                for line in (path.parent / artifact).read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        parseable = manifest.metrics.planner_parseable_count
        if parseable is None:
            parseable = sum(isinstance(row.get("trace"), dict) for row in rows)
        route_evaluable = manifest.metrics.planner_route_evaluable_count
        if route_evaluable is None:
            route_evaluable = parseable
        tool_evaluable = manifest.metrics.tool_selection_evaluable_count
        if tool_evaluable is None:
            tool_evaluable = parseable
        process_evaluable = manifest.metrics.process_evaluable_count
        if process_evaluable is None:
            process_evaluable = sum(
                bool((row.get("process") or {}).get("outcome_gate_passed"))
                for row in rows
            )
        process_efficient = manifest.metrics.process_efficient_count
        if process_efficient is None:
            process_efficient = sum(
                bool((row.get("process") or {}).get("outcome_gate_passed"))
                and bool((row.get("process") or {}).get("efficient"))
                for row in rows
            )
        process_inefficient = manifest.metrics.process_inefficient_count
        if process_inefficient is None:
            process_inefficient = process_evaluable - process_efficient
        lines.append(
            f"| {manifest.agent_model} | {parseable} | {route_evaluable} | "
            f"{tool_evaluable} | {process_evaluable} | {process_efficient} | "
            f"{process_inefficient} |"
        )
    return [*lines, ""]


def _count_failure_cause(rows: list[dict[str, Any]], cause: str) -> int:
    return sum(cause in (row.get("failure_causes") or []) for row in rows)


def _outcome_breakdown(
    rows: list[dict[str, Any]], field: str
) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "fail": 0})
    for row in rows:
        result[str(row[field])]["pass" if bool(row["passed"]) else "fail"] += 1
    return dict(result)


def _breakdown_report(
    title: str,
    manifests: list[tuple[Path, BaselineManifest]],
    results: dict[str, dict[str, dict[str, int]]],
) -> list[str]:
    runs = [manifest.run_id for _, manifest in manifests]
    headers = [f"{manifest.agent_model} ({path.parent.name})" for path, manifest in manifests]
    labels = sorted({label for run in runs for label in results[run]})
    lines = [f"## By {title}", ""]
    lines.append(f"| {title} | " + " | ".join(headers) + " |")
    lines.append("|---|" + "---:|" * len(runs))
    for label in labels:
        cells = []
        for run in runs:
            counts = results[run].get(label, {"pass": 0, "fail": 0})
            total = counts["pass"] + counts["fail"]
            rate = counts["pass"] / total if total else 0
            cells.append(f"{counts['pass']}/{total} ({rate:.1%})")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def _tool_execution_counts(rows: list[dict[str, Any]]) -> tuple[int, int]:
    """Toolが1回以上正常に実行された件数と、検索結果が1件以上あった件数。"""
    executed = found = 0
    for row in rows:
        results = [
            item["result"]
            for item in (row.get("trace") or {}).get("tool_results") or []
            if isinstance(item, dict) and isinstance(item.get("result"), dict)
        ]
        ok = [result for result in results if not result.get("error")]
        executed += bool(ok)
        found += any(int(result.get("count", 0)) > 0 for result in ok)
    return executed, found


def write_comparison_report(baselines_dir: Path) -> Path:
    path = baselines_dir / "comparison_latest.md"
    path.write_text(comparison_report(baselines_dir), encoding="utf-8")
    return path
