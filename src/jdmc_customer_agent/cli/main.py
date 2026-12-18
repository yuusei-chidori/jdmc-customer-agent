from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jdmc_customer_agent.agent import CustomerSupportAgent
from jdmc_customer_agent.common.settings import Settings
from jdmc_customer_agent.evaluation import GoldenDataset, OfflineEvaluator
from jdmc_customer_agent.evaluation.baselines import (
    MODEL_ARTIFACT_CHANGED_DURING_RUN,
    BaselineManifest,
    ModelIdentity,
    ModelIdentitySidecar,
    create_offline_manifest,
    get_harness_version,
    load_manifests,
    next_baseline_version,
    normalize_model_id,
    save_baseline,
    verify_model_identity_stability,
    write_comparison_report,
    write_identity_sidecar,
)
from jdmc_customer_agent.evaluation.facts import FactChecker
from jdmc_customer_agent.evaluation.judge import OutcomeJudge
from jdmc_customer_agent.evaluation.results_page import build_results_page
from jdmc_customer_agent.improvement import ImprovementHarness
from jdmc_customer_agent.improvement.loop import (
    ImprovementLoop,
    Proposer,
    load_split,
    save_split,
    split_golden,
)
from jdmc_customer_agent.online_eval.calibration import calibrate
from jdmc_customer_agent.online_eval.candidates import save_ood_candidate
from jdmc_customer_agent.online_eval.coverage import CoverageEvaluator
from jdmc_customer_agent.providers.ollama import OllamaProvider, ProviderError
from jdmc_customer_agent.schemas import AgentTrace
from jdmc_customer_agent.tools import KnowledgeBase
from jdmc_customer_agent.trial import Redactor, TrialStore, published_numbers
from jdmc_customer_agent.trial.server import DEFAULT_OOD_THRESHOLD, TrialService, serve

GOLDEN_VERSION = "golden_v001"

SMOKE_QUERIES = (
    ("A", "瑞香堂は何階ですか？"),
    ("B", "KTLの問い合わせ先を教えてください。"),
    ("C", "瑞香堂は何階で、問い合わせ先の内線は何番ですか？"),
    ("D", "今日11月1日時点で、開催中の催しはありますか？"),
    ("E", "みどり野駅でJDMC百貨店に近い出口を案内してください。"),
    ("F", "あのお店は何階ですか？"),
    ("G", "JDMC百貨店の9階にある婦人服売場を教えてください。"),
    ("H", "2028年1月のイベントを教えてください。"),
)


def _provider(settings: Settings) -> OllamaProvider:
    if settings.llm_provider != "ollama" or settings.embedding_provider != "ollama":
        raise ValueError("現在利用可能なProvider実装はollamaです")
    return OllamaProvider(settings.ollama_base_url, timeout=settings.ollama_timeout_seconds)


def _agent(
    settings: Settings, provider: OllamaProvider, prompt_dir: Path | None = None
) -> CustomerSupportAgent:
    return CustomerSupportAgent(
        provider=provider,
        model=settings.agent_model,
        knowledge=KnowledgeBase(settings.data_path, settings.agent_current_date),
        prompt_dir=prompt_dir or settings.root_dir / "agent" / "prompts",
        current_date=settings.agent_current_date.isoformat(),
    )


def _fact_checker(settings: Settings) -> FactChecker:
    knowledge = KnowledgeBase(settings.root_dir / "data")
    places = [tenant.name for tenant in knowledge.tenants if tenant.category == "サービス・施設"]
    places += [facility.name for facility in knowledge.facilities]
    return FactChecker(((event.title, event.keywords) for event in knowledge.events), places)


def _cases(settings: Settings, evaluation: bool = True) -> list[Any]:
    path = settings.root_dir / "eval" / "datasets" / f"{GOLDEN_VERSION}.jsonl"
    cases = GoldenDataset(path).load()
    dates = {case.snapshot_date for case in cases}
    if evaluation and dates != {settings.agent_current_date}:
        raise RuntimeError(
            f"基準日 {settings.agent_current_date} が {GOLDEN_VERSION} の基準日 "
            f"{', '.join(sorted(map(str, dates)))} と異なります。"
            "評価では AGENT_CURRENT_DATE を変えないでください。"
        )
    if evaluation and settings.agent_data_dir != "data":
        raise RuntimeError(
            f"データ {settings.agent_data_dir} は {GOLDEN_VERSION} の基準データ "
            "data/ と異なります。"
            "評価では AGENT_DATA_DIR を変えないでください。"
        )
    return cases


def _offline(
    settings: Settings,
    provider: OllamaProvider,
    prompt_dir: Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    evaluator = OfflineEvaluator(
        _agent(settings, provider, prompt_dir),
        OutcomeJudge(provider, settings.judge_model, settings.root_dir / "agent" / "prompts"),
        settings.root_dir / "eval",
        _fact_checker(settings),
    )
    return evaluator.run(_cases(settings), run_id=run_id)


def _coverage(settings: Settings, provider: OllamaProvider) -> CoverageEvaluator:
    return CoverageEvaluator(
        provider,
        settings.embedding_model,
        settings.embedding_dimensions,
        settings.root_dir / "eval" / "embeddings" / f"{GOLDEN_VERSION}.json",
    )


def _model_identity(provider: OllamaProvider, model: str) -> ModelIdentity:
    metadata = provider.model_metadata(model)
    if not metadata.get("digest"):
        raise ProviderError(f"Ollama Model digestを取得できません: {model}")
    size_value = metadata.get("size_bytes")
    return ModelIdentity(
        requested_model_id=model,
        resolved_model_id=str(metadata["resolved_model_id"]),
        digest=str(metadata["digest"]) if metadata.get("digest") else None,
        quantization=str(metadata["quantization"])
        if metadata.get("quantization")
        else None,
        parameter_size=str(metadata["parameter_size"])
        if metadata.get("parameter_size")
        else None,
        size_bytes=(
            size_value
            if isinstance(size_value, int) and not isinstance(size_value, bool)
            else None
        ),
        parent_model=str(metadata["parent_model"])
        if metadata.get("parent_model")
        else None,
        captured_at=str(metadata["captured_at"])
        if metadata.get("captured_at")
        else None,
        provenance="runtime_captured",
        verified_against_run=True,
    )


def _model_identities(
    settings: Settings, provider: OllamaProvider
) -> dict[str, ModelIdentity]:
    return {
        "agent": _model_identity(provider, settings.agent_model),
        "judge": _model_identity(provider, settings.judge_model),
        "embedding": _model_identity(provider, settings.embedding_model),
    }


def command_model_preflight(
    settings: Settings, provider: OllamaProvider
) -> dict[str, ModelIdentity]:
    identities = _model_identities(settings, provider)
    cases = _cases(settings)
    target = (
        settings.root_dir
        / "eval"
        / "baselines"
        / normalize_model_id(settings.agent_model)
    )
    print(f"Dataset: {GOLDEN_VERSION} ({len(cases)} cases)")
    print(f"Next baseline: {target / next_baseline_version(target)}")
    for role, identity in identities.items():
        print(f"{role}: {identity.model_dump_json()}")
    print("Model preflight: READY")
    return identities


def _diagnostic_status(trace: AgentTrace) -> str:
    if not trace.tool_calls:
        return "NO_TOOL_CALL"
    if any(item["result"].get("error") for item in trace.tool_results):
        return "TOOL_ERROR"
    if any(item["result"].get("count", 0) > 0 for item in trace.tool_results):
        return "MATCH_FOUND"
    return "SEARCH_ZERO_MATCHES"


def command_agent(
    settings: Settings, provider: OllamaProvider, *, debug: bool = False
) -> None:
    agent = _agent(settings, provider)
    print("JDMC百貨店 受付Agent（終了: exit または Ctrl-D）")
    print(f"Agent model: {settings.agent_model}")
    while True:
        try:
            query = input("> ").strip()
        except EOFError:
            print()
            break
        if query.casefold() in {"exit", "quit"}:
            break
        if not query:
            continue
        trace = agent.run(query)
        print(f"受付Agent: {trace.final_answer}")
        if debug:
            diagnostic = {
                "status": _diagnostic_status(trace),
                "planner_plan": trace.planner_plan.model_dump(mode="json")
                if trace.planner_plan
                else None,
                "executed_tool_calls": [
                    call.model_dump(mode="json") for call in trace.tool_calls
                ],
                "tool_results": trace.tool_results,
                "retrieval_fallback_used": trace.retrieval_fallback_used,
                "invalid_tool_call_count": trace.invalid_tool_call_count,
            }
            print("診断Trace:")
            print(json.dumps(diagnostic, ensure_ascii=False, indent=2))


def command_eval_offline(
    settings: Settings,
    provider: OllamaProvider,
    save_formal_baseline: bool = False,
    smoke_artifact: str | None = None,
    preflight_identities: dict[str, ModelIdentity] | None = None,
) -> Path | None:
    before = (
        preflight_identities
        if save_formal_baseline and preflight_identities is not None
        else _model_identities(settings, provider)
        if save_formal_baseline
        else None
    )
    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    ollama_version = provider.server_version() if save_formal_baseline else None
    cases = _cases(settings)
    evaluator = OfflineEvaluator(
        _agent(settings, provider),
        OutcomeJudge(provider, settings.judge_model, settings.root_dir / "agent" / "prompts"),
        settings.root_dir / "eval",
        _fact_checker(settings),
    )
    result = evaluator.run(cases)
    completed_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    rows = result["rows"]
    passed = sum(bool(row["passed"]) for row in rows)
    print(f"Offline evaluation: {passed}/{len(rows)} pass")
    print(f"Report: {result['report_path']}")
    if save_formal_baseline:
        assert before is not None
        after = _model_identities(settings, provider)
        artifact_status = verify_model_identity_stability(before, after)
        if artifact_status == MODEL_ARTIFACT_CHANGED_DURING_RUN:
            raise RuntimeError(
                "Evaluation中にModel artifact digestが変化しました。正式Baselineは保存しません。"
            )
        agent_identity = before["agent"]
        manifest = create_offline_manifest(
            settings.root_dir,
            agent_model=settings.agent_model,
            judge_model=settings.judge_model,
            embedding_model=settings.embedding_model,
            agent_current_date=settings.agent_current_date.isoformat(),
            dataset_version=GOLDEN_VERSION,
            run_id=str(result["run_id"]),
            cases=cases,
            rows=list(rows),
            started_at=started_at,
            completed_at=completed_at,
            model_metadata={
                "resolved_model_digest": agent_identity.digest,
                "quantization": agent_identity.quantization,
                "parent_model": agent_identity.parent_model,
            },
            model_identities=before,
            model_artifact_status=artifact_status,
            ollama_version=ollama_version,
        )
        smoke_path = Path(smoke_artifact) if smoke_artifact else None
        if smoke_path is not None and not smoke_path.is_absolute():
            smoke_path = settings.root_dir / smoke_path
        destination = save_baseline(
            settings.root_dir / "eval" / "baselines",
            manifest,
            {
                "report.md": Path(result["report_path"]),
                "results.jsonl": Path(result["result_path"]),
                "smoke.jsonl": smoke_path,
            },
        )
        print(f"Formal baseline: {destination}")
        return destination
    return None


def command_eval_smoke(settings: Settings, provider: OllamaProvider) -> Path:
    agent = _agent(settings, provider)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = (
        settings.root_dir
        / "eval"
        / "results"
        / f"smoke-{timestamp}-{normalize_model_id(settings.agent_model)}.jsonl"
    )
    rows: list[dict[str, Any]] = []
    for case_id, query in SMOKE_QUERIES:
        started = time.perf_counter()
        try:
            trace = agent.run(query)
            row = {
                "case_id": case_id,
                "agent_model": settings.agent_model,
                "query": query,
                "runtime_error": None,
                "latency_ms": trace.latency_ms,
                "trace": trace.model_dump(mode="json"),
            }
        except Exception as exc:
            row = {
                "case_id": case_id,
                "agent_model": settings.agent_model,
                "query": query,
                "runtime_error": {
                    "type": type(exc).__name__,
                    "message": str(exc),
                },
                "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                "trace": None,
            }
        rows.append(row)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows),
            encoding="utf-8",
        )
    passed = sum(row["runtime_error"] is None for row in rows)
    print(f"Smoke runtime: {passed}/{len(rows)} without crash")
    print(f"Smoke trace: {path}")
    blocking = [
        row
        for row in rows
        if row["runtime_error"] is not None
        and row["runtime_error"]["type"] != "PlanningError"
    ]
    if blocking:
        raise RuntimeError("Smoke Infrastructure Gateに失敗しました")
    return path


def command_model_smoke(settings: Settings, provider: OllamaProvider) -> Path:
    command_model_preflight(settings, provider)
    return command_eval_smoke(settings, provider)


def command_model_baseline(settings: Settings, provider: OllamaProvider) -> Path:
    before = command_model_preflight(settings, provider)
    smoke = command_eval_smoke(settings, provider)
    destination = command_eval_offline(
        settings,
        provider,
        save_formal_baseline=True,
        smoke_artifact=str(smoke),
        preflight_identities=before,
    )
    assert destination is not None
    command_compare_baselines(settings)
    return destination


def _backfilled(identity: ModelIdentity) -> ModelIdentity:
    return identity.model_copy(
        update={"provenance": "backfilled_post_run", "verified_against_run": False}
    )


def _historical_agent_identity(
    manifest: BaselineManifest, current: ModelIdentity
) -> ModelIdentity:
    if manifest.resolved_model_digest:
        return ModelIdentity(
            requested_model_id=manifest.agent_model,
            resolved_model_id=manifest.agent_model,
            digest=manifest.resolved_model_digest,
            quantization=manifest.quantization,
            parameter_size=None,
            size_bytes=None,
            parent_model=manifest.parent_model,
            captured_at=None,
            provenance="runtime_captured",
            verified_against_run=True,
        )
    return _backfilled(current)


def command_backfill_model_identities(
    settings: Settings, provider: OllamaProvider
) -> None:
    for manifest_path, manifest in load_manifests(
        settings.root_dir / "eval" / "baselines"
    ):
        if (manifest_path.parent / "model_identity.json").exists():
            continue
        agent_current = _model_identity(provider, manifest.agent_model)
        identities = {
            "agent": _historical_agent_identity(manifest, agent_current),
            "judge": _backfilled(_model_identity(provider, manifest.judge_model)),
            "embedding": _backfilled(
                _model_identity(provider, manifest.embedding_model)
            ),
        }
        path = write_identity_sidecar(
            manifest_path.parent,
            ModelIdentitySidecar(
                artifact_status="HISTORICAL_IDENTITY_BACKFILL",
                model_identities=identities,
            ),
        )
        print(f"Backfilled identity: {path}")


def command_calibrate(settings: Settings, provider: OllamaProvider) -> None:
    path = calibrate(
        _coverage(settings, provider),
        _cases(settings, evaluation=False),
        settings.root_dir / "eval" / "reports",
    )
    print(f"Calibration report: {path}")
    print("thresholdは自動設定していません。分布を確認してOOD_THRESHOLDへ設定してください。")


def command_eval_online(settings: Settings, provider: OllamaProvider, query: str) -> None:
    trace = _agent(settings, provider).run(query)
    result = _coverage(settings, provider).evaluate(
        query,
        trace.route_category,
        _cases(settings, evaluation=False),
        settings.online_top_k,
        settings.ood_threshold,
    )
    online_dir = settings.root_dir / "eval" / "results"
    online_dir.mkdir(parents=True, exist_ok=True)
    (online_dir / "online_latest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["coverage"] == "ood":
        candidate = save_ood_candidate(
            provider,
            settings.golden_generator_model,
            query,
            settings.root_dir / "eval" / "datasets" / "candidates",
        )
        print(f"Golden candidate（自動Promotionなし）: {candidate}")


def _latest_rows(eval_dir: Path) -> list[dict[str, Any]]:
    candidates = sorted(
        (eval_dir / "results").glob("offline-*.jsonl"), key=lambda path: path.stat().st_mtime
    )
    if not candidates:
        raise RuntimeError(
            "Offline評価結果がありません。先に make eval-offline を実行してください。"
        )
    with candidates[-1].open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def command_improve(settings: Settings, provider: OllamaProvider) -> None:
    baseline = _latest_rows(settings.root_dir / "eval")
    if len(baseline) != 100:
        raise RuntimeError("改善には100件すべてのBaseline結果が必要です")
    harness = ImprovementHarness(settings.root_dir, provider, settings.golden_generator_model)
    candidate = harness.create_candidate(baseline)

    def full_regression(path: Path) -> list[dict[str, Any]]:
        result = _offline(
            settings,
            provider,
            path / "agent" / "prompts",
            run_id=f"regression-{path.name}",
        )
        return list(result["rows"])

    decision = harness.regress_and_decide(candidate, baseline, full_regression)
    print(json.dumps(decision, ensure_ascii=False, indent=2))
    print("Acceptの場合も自動Promotionは行いません。")


def _split_path(settings: Settings) -> Path:
    return settings.root_dir / "eval" / "datasets" / "splits" / f"{GOLDEN_VERSION}.json"


def command_golden_split(settings: Settings) -> None:
    path = _split_path(settings)
    if path.exists():
        raise RuntimeError(f"分割はすでにあります（上書きしません）: {path}")
    split = split_golden(_cases(settings, evaluation=False), salt=GOLDEN_VERSION)
    save_split(path, split)
    print(f"作業用 {len(split.working)}件、非公開 {len(split.holdout)}件: {path}")


def command_auto_improve(
    settings: Settings, provider: OllamaProvider, rounds: int, candidates: int
) -> None:
    path = _split_path(settings)
    if not path.exists():
        raise RuntimeError(
            f"Goldenの分割がありません。先に make golden-split を実行してください: {path}"
        )
    cases = {case.case_id: case for case in _cases(settings)}
    knowledge = KnowledgeBase(settings.root_dir / "data")
    protected = [tenant.name for tenant in knowledge.tenants]
    protected += [facility.name for facility in knowledge.facilities]
    protected += [event.title for event in knowledge.events]

    def evaluate(candidate_root: Path, case_ids: list[str]) -> list[dict[str, Any]]:
        evaluator = OfflineEvaluator(
            _agent(settings, provider, candidate_root / "agent" / "prompts"),
            OutcomeJudge(provider, settings.judge_model, settings.root_dir / "agent" / "prompts"),
            settings.root_dir / "eval",
            _fact_checker(settings),
        )
        run_id = f"loop-{candidate_root.name}-{len(case_ids)}-{uuid.uuid4().hex[:6]}"
        rows = evaluator.run([cases[case_id] for case_id in case_ids], run_id=run_id)["rows"]
        return list(rows)

    loop = ImprovementLoop(
        settings.root_dir,
        Proposer(provider, settings.improver_model),
        evaluate,
        load_split(path),
        cases,
        protected,
    )
    print(f"Agent: {settings.agent_model} / 提案: {settings.improver_model}")
    result = loop.run(rounds=rounds, candidates_per_round=candidates)
    print(f"開始時点: 作業用 {result.baseline_working}、非公開 {result.baseline_holdout}")
    print(f"採用: {len(result.accepted)}件 / 試行: {len(result.attempts)}件")
    print(f"Report: {Path(result.run_dir) / 'report.md'}")
    print("採用候補も agent/ へは自動で反映しません。レポートを確認して取り込んでください。")


def command_compare_baselines(settings: Settings) -> None:
    path = write_comparison_report(settings.root_dir / "eval" / "baselines")
    print(f"Comparison report: {path}")


def command_results_page(settings: Settings) -> None:
    path = build_results_page(
        settings.root_dir / "eval" / "baselines",
        _cases(settings),
        settings.root_dir / "eval" / "reports" / "results-page.html",
    )
    print(f"Results page: {path}")


def _trial_store(settings: Settings) -> TrialStore:
    return TrialStore(settings.root_dir / settings.trial_log_dir / "trial.sqlite3")


def _trial_coverage(settings: Settings, provider: OllamaProvider) -> Any:
    evaluator = _coverage(settings, provider)
    cases = _cases(settings, evaluation=False)

    def nearest(question: str, route_category: str) -> dict[str, Any]:
        result = evaluator.evaluate(question, route_category, cases, 1, None)
        top = result["top_k"][0] if result["top_k"] else {}
        return {
            "similarity": top.get("similarity"),
            "nearest_case_id": top.get("case_id"),
            "nearest_query": top.get("query"),
        }

    return nearest


def command_trial_server(
    settings: Settings, provider: OllamaProvider, host: str, port: int
) -> None:
    if not settings.data_path.is_dir():
        raise RuntimeError(f"データが見つかりません: {settings.data_path}")
    root = settings.root_dir
    service = TrialService(
        agent=_agent(settings, provider),
        coverage=_trial_coverage(settings, provider),
        redact=Redactor(published_numbers(settings.data_path)),
        store=_trial_store(settings),
        metadata={
            "agent_model": settings.agent_model,
            "harness_version": get_harness_version(root) or "unknown",
            "current_date": settings.agent_current_date.isoformat(),
            "data_dir": settings.agent_data_dir,
        },
        ood_threshold=settings.ood_threshold or DEFAULT_OOD_THRESHOLD,
    )
    removed = service.store.purge(settings.trial_retention_days)
    print(f"試験用チャット: http://{host or '127.0.0.1'}:{port}/  確認画面: /review")
    print(
        f"モデル {settings.agent_model}・基準日 {settings.agent_current_date}・"
        f"データ {settings.agent_data_dir}・記録の保存 {settings.trial_retention_days}日"
        f"（起動時に {removed}件削除）"
    )
    serve(service, host, port, settings.trial_retention_days)


def command_trial_purge(settings: Settings) -> None:
    removed = _trial_store(settings).purge(settings.trial_retention_days)
    print(f"{settings.trial_retention_days}日より古い記録を {removed}件削除しました")


def command_trial_export(settings: Settings) -> None:
    rows = _trial_store(settings).export_reviewed()
    out_dir = settings.root_dir / "eval" / "datasets" / "candidates"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"trial-{datetime.now().strftime('%Y%m%d-%H%M%S')}.jsonl"
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    print(f"確認済みの {len(rows)}件を書き出しました（Golden への追加は人が判断）: {path}")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="JDMC百貨店 顧客対応 Agent Harness")
    subcommands = result.add_subparsers(dest="command", required=True)
    agent = subcommands.add_parser("agent")
    agent.add_argument("--model")
    agent.add_argument("--debug", action="store_true")
    offline = subcommands.add_parser("eval-offline")
    offline.add_argument("--model")
    offline.add_argument("--save-baseline", action="store_true")
    offline.add_argument("--smoke-artifact")
    smoke = subcommands.add_parser("eval-smoke")
    smoke.add_argument("--model")
    preflight = subcommands.add_parser("model-preflight")
    preflight.add_argument("--model")
    model_smoke = subcommands.add_parser("model-smoke")
    model_smoke.add_argument("--model")
    model_baseline = subcommands.add_parser("model-baseline")
    model_baseline.add_argument("--model")
    subcommands.add_parser("backfill-model-identities")
    subcommands.add_parser("calibrate-ood")
    online = subcommands.add_parser("eval-online")
    online.add_argument("--query", required=True)
    online.add_argument("--model")
    improve = subcommands.add_parser("improve")
    improve.add_argument("--model")
    subcommands.add_parser("golden-split")
    auto_improve = subcommands.add_parser("auto-improve")
    auto_improve.add_argument("--model")
    auto_improve.add_argument("--rounds", type=int, default=2)
    auto_improve.add_argument("--candidates", type=int, default=3)
    subcommands.add_parser("compare-baselines")
    subcommands.add_parser("results-page")
    trial = subcommands.add_parser("trial-server")
    trial.add_argument("--model")
    trial.add_argument("--host", default="127.0.0.1")
    trial.add_argument("--port", type=int, default=8080)
    subcommands.add_parser("trial-purge")
    subcommands.add_parser("trial-export")
    return result


def main() -> None:
    arguments = parser().parse_args()
    try:
        settings = Settings.from_env().with_agent_model(
            getattr(arguments, "model", None)
        )
        provider = _provider(settings)
        if arguments.command == "agent":
            command_agent(settings, provider, debug=bool(arguments.debug))
        elif arguments.command == "eval-offline":
            command_eval_offline(
                settings,
                provider,
                bool(arguments.save_baseline),
                arguments.smoke_artifact,
            )
        elif arguments.command == "eval-smoke":
            command_eval_smoke(settings, provider)
        elif arguments.command == "model-preflight":
            command_model_preflight(settings, provider)
        elif arguments.command == "model-smoke":
            command_model_smoke(settings, provider)
        elif arguments.command == "model-baseline":
            command_model_baseline(settings, provider)
        elif arguments.command == "backfill-model-identities":
            command_backfill_model_identities(settings, provider)
        elif arguments.command == "calibrate-ood":
            command_calibrate(settings, provider)
        elif arguments.command == "eval-online":
            command_eval_online(settings, provider, str(arguments.query))
        elif arguments.command == "improve":
            command_improve(settings, provider)
        elif arguments.command == "golden-split":
            command_golden_split(settings)
        elif arguments.command == "auto-improve":
            command_auto_improve(
                settings, provider, int(arguments.rounds), int(arguments.candidates)
            )
        elif arguments.command == "compare-baselines":
            command_compare_baselines(settings)
        elif arguments.command == "results-page":
            command_results_page(settings)
        elif arguments.command == "trial-server":
            command_trial_server(settings, provider, str(arguments.host), int(arguments.port))
        elif arguments.command == "trial-purge":
            command_trial_purge(settings)
        elif arguments.command == "trial-export":
            command_trial_export(settings)
    except (ProviderError, RuntimeError, ValueError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
