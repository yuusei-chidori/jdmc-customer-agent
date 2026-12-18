from __future__ import annotations

import json
from pathlib import Path

from jdmc_customer_agent.evaluation.dataset import GoldenDataset
from jdmc_customer_agent.evaluation.results_page import build_results_page

ROOT = Path(__file__).parents[1]
CASES = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()[:2]


def _baseline(folder: Path, passed: list[bool], answer: str) -> None:
    folder.mkdir(parents=True)
    rows = [
        {
            "case_id": case.case_id,
            "passed": ok,
            "route_category": case.category,
            "tool_calls": [{"tool": "search_tenants", "arguments": {"query": "瑞香堂"}}],
            "final_answer": answer,
            "failure_causes": [] if ok else ["FINAL_ANSWER_ERROR", "JUDGE_SUSPECT"],
            "outcome": {"reason": "ok"},
            "fact_check": {"missing": []},
            "trace": {"tool_results": [{"result": {"count": 0}}]},
        }
        for case, ok in zip(CASES, passed, strict=True)
    ]
    (folder / "results.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    manifest = {"agent_model": "m:1b", "harness_version": "harness-v9", "git_commit": "abcdef0123"}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _data(page: Path) -> dict[str, object]:
    html = page.read_text(encoding="utf-8")
    payload = html.split('type="application/json">', 1)[1].split("</script>", 1)[0]
    return json.loads(payload.replace("<\\/", "</"))  # type: ignore[no-any-return]


def test_page_compares_the_latest_two_baselines(tmp_path: Path) -> None:
    model = tmp_path / "baselines" / "m-1b"
    _baseline(model / "baseline_v001", [False, False], "古い")
    _baseline(model / "baseline_v009", [True, False], "前回")
    _baseline(model / "baseline_v010", [True, True], "</script>今回")
    (tmp_path / "baselines" / "single").mkdir()
    page = build_results_page(tmp_path / "baselines", CASES, tmp_path / "out" / "page.html")
    data = _data(page)
    assert data["models"] == [
        {
            "name": "m:1b",
            "version": "harness-v9",
            "commit": "abcdef0",
            "baseline": "baseline_v010（前回 baseline_v009）",
            "pass": 2,
            "prev": 1,
        }
    ]
    first, second = (case["r"][0] for case in data["cases"])  # type: ignore[index]
    assert (first["p"], first["pp"]) == (True, True)
    assert (second["p"], second["pp"]) == (True, False)
    assert first["answer"] == "</script>今回"
    assert first["calls"] == ["search_tenants(query=瑞香堂)"]
    assert "JUDGE_SUSPECT" not in second["causes"]
    assert "</script>今回" not in page.read_text(encoding="utf-8")
