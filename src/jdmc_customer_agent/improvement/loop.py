"""自己改善ループ: 候補の提案 → 検証 → 作業用セットで評価 → 非公開セットで確認 → 採否。

採用された候補も agent/ へは自動で反映しない。人がレポートを確認して取り込む。
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from jdmc_customer_agent.agent.planner import load_planner_guide
from jdmc_customer_agent.improvement.harness import _python_tree_digest
from jdmc_customer_agent.providers.base import LLMProvider
from jdmc_customer_agent.schemas import GoldenCase

# 候補が編集してよいファイル。data/・eval/・Pythonコードは対象外
EDITABLE_FILES = (
    "agent/prompts/planner.md",
    "agent/prompts/refusal_review.md",
    "agent/prompts/system.md",
    "agent/config/few_shot.json",
    "agent/config/tool_descriptions.yaml",
    "agent/config/routing.yaml",
)
_MIN_COPIED_QUERY = 8

Evaluate = Callable[[Path, list[str]], list[dict[str, Any]]]


@dataclass(frozen=True)
class GoldenSplit:
    working: list[str]
    holdout: list[str]

    def to_dict(self) -> dict[str, list[str]]:
        return {"working": self.working, "holdout": self.holdout}


def split_golden(
    cases: Iterable[GoldenCase], holdout_ratio: float = 0.3, salt: str = "golden_v001"
) -> GoldenSplit:
    """カテゴリごとに、case_idのハッシュ順で一定割合を非公開セットにする（決定的）。"""
    by_category: dict[str, list[str]] = defaultdict(list)
    for case in cases:
        by_category[case.category].append(case.case_id)
    working: list[str] = []
    holdout: list[str] = []
    for ids in by_category.values():
        ordered = sorted(
            ids, key=lambda case_id: hashlib.sha256(f"{salt}:{case_id}".encode()).hexdigest()
        )
        count = max(1, round(len(ordered) * holdout_ratio)) if len(ordered) > 1 else 0
        holdout += ordered[:count]
        working += ordered[count:]
    return GoldenSplit(sorted(working), sorted(holdout))


def load_split(path: Path) -> GoldenSplit:
    data = json.loads(path.read_text(encoding="utf-8"))
    return GoldenSplit(list(data["working"]), list(data["holdout"]))


def save_split(path: Path, split: GoldenSplit) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(split.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def failure_summary(
    rows: list[dict[str, Any]], cases: dict[str, GoldenCase], limit: int = 25
) -> list[dict[str, Any]]:
    """提案モデルに渡す、作業用セットの失敗の要約（期待事実の文面は渡さない）。"""
    summary = []
    for row in rows:
        if row.get("passed"):
            continue
        case = cases[str(row["case_id"])]
        trace = row.get("trace") or {}
        summary.append(
            {
                "case_id": case.case_id,
                "category": case.category,
                "query": case.user_query,
                "causes": [c for c in row.get("failure_causes") or [] if c != "FINAL_ANSWER_ERROR"],
                "route": trace.get("route_category"),
                "tool_calls": trace.get("tool_calls", []),
                "result_counts": [
                    (item.get("result") or {}).get("count")
                    for item in trace.get("tool_results", [])
                ],
                "answer": str(row.get("final_answer") or "")[:200],
                "missing_values": (row.get("fact_check") or {}).get("missing", []),
            }
        )
    return summary[:limit]


@dataclass(frozen=True)
class Proposal:
    file: str
    content: str
    rationale: str


PROPOSAL_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "file": {"enum": list(EDITABLE_FILES)},
        "content": {"type": "string"},
        "rationale": {"type": "string"},
    },
    "required": ["file", "content", "rationale"],
    "additionalProperties": False,
}


class Proposer:
    def __init__(self, provider: LLMProvider, model: str) -> None:
        self.provider = provider
        self.model = model

    def propose(
        self,
        files: dict[str, str],
        failures: list[dict[str, Any]],
        tried: list[str],
        focus: dict[str, Any] | None = None,
    ) -> Proposal:
        # temperature 0 では同じ入力に同じ案が返るため、候補ごとに狙う失敗を変える
        focus_text = (
            "\n今回は特に次の失敗を直すことに集中してください:\n"
            f"{json.dumps(focus, ensure_ascii=False)}\n"
            if focus
            else ""
        )
        prompt = (
            "あなたは百貨店受付Agentのプロンプト・設定を改善するエンジニアです。\n"
            "作業用テストの失敗を読み、失敗を減らすために、次のファイルのうち1つだけを書き換えてください。\n"
            "規則:\n"
            "- 書き換えるのは1ファイルだけ。JSON・YAMLは形式を壊さないこと\n"
            "- Tool名・引数名・route_categoryの値は変えないこと\n"
            "- 実在の店舗名・ブランド名・イベント名・駅名を新しく書かないこと"
            "（例は架空の名前にする）\n"
            "- 失敗した質問の文面をそのまま書き写さないこと\n"
            "- 今うまくいっている質問を壊さないよう、変更は小さく具体的にすること\n"
            f"\n現在のファイル:\n{json.dumps(files, ensure_ascii=False, indent=1)}\n"
            f"\n失敗の要約:\n{json.dumps(failures, ensure_ascii=False)}\n"
            "\nこれまでに試して不採用になった案（同じ案は避ける）:\n"
            f"{json.dumps(tried, ensure_ascii=False)}\n"
            f"{focus_text}"
            "\nfile に書き換えるファイル名、content に書き換え後のファイル全文、"
            "rationale に狙いを1〜2文で返してください。"
        )
        text, _ = self.provider.generate(
            model=self.model, prompt=prompt, json_schema=PROPOSAL_SCHEMA
        )
        data = json.loads(text)
        file = str(data["file"])
        if file not in EDITABLE_FILES:
            raise ValueError(f"編集できないファイルです: {file}")
        content = str(data["content"])
        return Proposal(
            file, content if content.endswith("\n") else content + "\n", str(data["rationale"])
        )


def read_editable(root: Path) -> dict[str, str]:
    return {name: (root / name).read_text(encoding="utf-8") for name in EDITABLE_FILES}


def build_candidate(base: Path, destination: Path, proposal: Proposal) -> Path:
    shutil.copytree(base / "agent", destination / "agent", dirs_exist_ok=True)
    (destination / proposal.file).write_text(proposal.content, encoding="utf-8")
    return destination


def validate_candidate(
    candidate: Path,
    base: Path,
    protected_names: Iterable[str],
    holdout_queries: Iterable[str],
) -> list[str]:
    """評価に進めない候補の理由。空なら評価してよい。"""
    problems: list[str] = []
    try:
        load_planner_guide(candidate / "agent" / "config")
    except Exception as exc:  # 設定の読み込み失敗はすべて不採用の理由
        problems.append(f"設定を読み込めません: {exc}")
    for name in (
        "agent/prompts/planner.md",
        "agent/prompts/refusal_review.md",
        "agent/prompts/system.md",
    ):
        if not (candidate / name).read_text(encoding="utf-8").strip():
            problems.append(f"{name} が空です")
    candidate_text = "\n".join(read_editable(candidate).values())
    base_text = "\n".join(read_editable(base).values())
    # 知識ベースの固有名を新しく書くと、テストの答えがプロンプトに漏れる
    leaked = sorted(
        {name for name in protected_names if name in candidate_text and name not in base_text}
    )
    if leaked:
        problems.append(f"知識ベースの名前が追加されています: {', '.join(leaked)}")
    copied = [q for q in holdout_queries if len(q) >= _MIN_COPIED_QUERY and q in candidate_text]
    if copied:
        problems.append(f"非公開セットの質問が書き写されています: {len(copied)}件")
    return problems


@dataclass
class Decision:
    accepted: bool
    stage: str
    reason: str
    working: tuple[int, int] = (0, 0)
    holdout: tuple[int, int] | None = None


def _passes(rows: list[dict[str, Any]]) -> set[str]:
    return {str(row["case_id"]) for row in rows if row.get("passed")}


def judge_working(
    base: list[dict[str, Any]], candidate: list[dict[str, Any]], max_new_failures: int = 1
) -> Decision:
    before, after = _passes(base), _passes(candidate)
    new_failures = sorted(before - after)
    counts = (len(before), len(after))
    if len(after) <= len(before):
        return Decision(
            False, "working", f"作業用セットで改善なし ({counts[0]} → {counts[1]})", counts
        )
    if len(new_failures) > max_new_failures:
        reason = f"作業用セットで新たな失敗が多い: {', '.join(new_failures)}"
        return Decision(False, "working", reason, counts)
    return Decision(True, "working", f"作業用セットで改善 ({counts[0]} → {counts[1]})", counts)


def judge_holdout(base: list[dict[str, Any]], candidate: list[dict[str, Any]]) -> Decision:
    before, after = len(_passes(base)), len(_passes(candidate))
    if after < before:
        return Decision(
            False, "holdout", f"非公開セットで悪化 ({before} → {after})", holdout=(before, after)
        )
    return Decision(
        True, "holdout", f"非公開セットで悪化なし ({before} → {after})", holdout=(before, after)
    )


@dataclass
class Attempt:
    round: int
    index: int
    focus: str
    file: str
    rationale: str
    candidate: str
    accepted: bool
    stage: str
    reason: str
    working: tuple[int, int] | None = None
    holdout: tuple[int, int] | None = None


@dataclass
class LoopResult:
    run_dir: str
    baseline_working: int
    baseline_holdout: int
    accepted: list[str] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)


class ImprovementLoop:
    def __init__(
        self,
        root: Path,
        proposer: Proposer,
        evaluate: Evaluate,
        split: GoldenSplit,
        cases: dict[str, GoldenCase],
        protected_names: Iterable[str],
        run_dir: Path | None = None,
    ) -> None:
        self.root = root
        self.proposer = proposer
        self.evaluate = evaluate
        self.split = split
        self.cases = cases
        self.protected_names = sorted(set(protected_names))
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_dir = run_dir or root / "improvement" / "candidates" / f"loop-{stamp}"
        # 直近に採用した候補の評価結果（次のRoundの基準になる）
        self._last_working: list[dict[str, Any]] = []
        self._last_holdout: list[dict[str, Any]] = []

    def run(self, rounds: int = 2, candidates_per_round: int = 3) -> LoopResult:
        before = _python_tree_digest(self.root)
        self.run_dir.mkdir(parents=True, exist_ok=False)
        holdout_queries = [self.cases[case_id].user_query for case_id in self.split.holdout]
        base = self.root
        base_rows = self.evaluate(base, self.split.working + self.split.holdout)
        working_ids, holdout_ids = set(self.split.working), set(self.split.holdout)
        base_working = [row for row in base_rows if row["case_id"] in working_ids]
        base_holdout = [row for row in base_rows if row["case_id"] in holdout_ids]
        result = LoopResult(
            str(self.run_dir), len(_passes(base_working)), len(_passes(base_holdout))
        )
        tried: list[str] = []
        attempt_number = 0
        for round_number in range(1, rounds + 1):
            failures = failure_summary(base_working, self.cases)
            if not failures:
                break
            for index in range(1, candidates_per_round + 1):
                focus = failures[attempt_number % len(failures)]
                attempt_number += 1
                destination = self.run_dir / f"round-{round_number}" / f"candidate-{index}"
                attempt = self._try(
                    base,
                    destination,
                    failures,
                    tried,
                    base_working,
                    base_holdout,
                    holdout_queries,
                    round_number,
                    index,
                    focus,
                )
                result.attempts.append(attempt)
                self._write(result)
                if attempt.accepted:
                    result.accepted.append(attempt.candidate)
                    base = destination
                    base_working = self._last_working
                    base_holdout = self._last_holdout
                    break
                tried.append(f"{attempt.file}: {attempt.rationale}（{attempt.reason}）")
        if _python_tree_digest(self.root) != before:
            raise RuntimeError("改善ループ中にPythonコードが変更されました")
        self._write(result)
        return result

    def _try(
        self,
        base: Path,
        destination: Path,
        failures: list[dict[str, Any]],
        tried: list[str],
        base_working: list[dict[str, Any]],
        base_holdout: list[dict[str, Any]],
        holdout_queries: list[str],
        round_number: int,
        index: int,
        focus: dict[str, Any],
    ) -> Attempt:
        focus_id = str(focus["case_id"])
        try:
            proposal = self.proposer.propose(read_editable(base), failures, tried, focus)
        except Exception as exc:  # 提案の解析失敗も1回の不採用として記録する
            return Attempt(
                round_number,
                index,
                focus_id,
                "-",
                "-",
                "-",
                False,
                "proposal",
                f"提案を解析できません: {exc}",
            )
        build_candidate(base, destination, proposal)
        (destination / "proposal.json").write_text(
            json.dumps(asdict(proposal), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        attempt = Attempt(
            round_number,
            index,
            focus_id,
            proposal.file,
            proposal.rationale,
            str(destination),
            False,
            "",
            "",
        )
        problems = validate_candidate(destination, base, self.protected_names, holdout_queries)
        if problems:
            attempt.stage, attempt.reason = "validation", "; ".join(problems)
            return attempt
        working_rows = self.evaluate(destination, self.split.working)
        working = judge_working(base_working, working_rows)
        attempt.working = working.working
        if not working.accepted:
            attempt.stage, attempt.reason = working.stage, working.reason
            return attempt
        holdout_rows = self.evaluate(destination, self.split.holdout)
        holdout = judge_holdout(base_holdout, holdout_rows)
        attempt.holdout = holdout.holdout
        attempt.accepted, attempt.stage, attempt.reason = (
            holdout.accepted,
            holdout.stage,
            holdout.reason,
        )
        if attempt.accepted:
            self._last_working, self._last_holdout = working_rows, holdout_rows
        return attempt

    def _write(self, result: LoopResult) -> None:
        (self.run_dir / "summary.json").write_text(
            json.dumps(asdict(result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        lines = [
            f"# 自己改善ループ: {self.run_dir.name}",
            "",
            f"- 開始時点: 作業用 {result.baseline_working}/{len(self.split.working)}、"
            f"非公開 {result.baseline_holdout}/{len(self.split.holdout)}",
            f"- 採用: {len(result.accepted)}件（agent/ へは自動反映しない）",
            "",
            "| Round | # | 狙った失敗 | ファイル | 段階 | 結果 | 作業用 | 非公開 | 狙い |",
            "|---:|---:|---|---|---|---|---|---|---|",
        ]
        for a in result.attempts:
            working = f"{a.working[0]}→{a.working[1]}" if a.working else "—"
            holdout = f"{a.holdout[0]}→{a.holdout[1]}" if a.holdout else "—"
            verdict = "採用" if a.accepted else "不採用"
            lines.append(
                f"| {a.round} | {a.index} | {a.focus} | `{a.file}` | {a.stage} "
                f"| {verdict}: {a.reason} "
                f"| {working} | {holdout} | {a.rationale} |"
            )
        (self.run_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
