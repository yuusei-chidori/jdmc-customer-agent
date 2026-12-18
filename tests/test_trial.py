from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from jdmc_customer_agent.cli.main import _cases, parser
from jdmc_customer_agent.common.settings import Settings
from jdmc_customer_agent.schemas import AgentTrace, ToolCall
from jdmc_customer_agent.trial import Redactor, TrialStore, published_numbers
from jdmc_customer_agent.trial.server import (
    TrialService,
    allowed_client,
    check_bind_host,
    make_handler,
)

ROOT = Path(__file__).resolve().parents[1]
METADATA = {
    "agent_model": "fake:1b",
    "harness_version": "harness-v0.0.0",
    "current_date": "2026-11-04",
    "data_dir": "data",
}


class FakeAgent:
    def __init__(self, fail: bool = False) -> None:
        self.queries: list[str] = []
        self.fail = fail

    def run(self, user_query: str) -> AgentTrace:
        self.queries.append(user_query)
        if self.fail:
            raise RuntimeError("ollama down")
        return AgentTrace(
            run_id="agent-test",
            user_query=user_query,
            route_category="tenant_location",
            tool_calls=[ToolCall(tool="search_tenants", arguments={"query": "瑞香堂"})],
            tool_results=[{"tool": "search_tenants", "result": {"matches": [], "count": 0}}],
            final_answer="瑞香堂は1階にございます。",
            latency_ms=1234.5,
        )


def _service(
    tmp_path: Path, agent: FakeAgent | None = None, similarity: float | None = 0.9
) -> TrialService:
    def coverage(question: str, route: str) -> dict[str, Any]:
        if similarity is None:
            raise RuntimeError("embedding down")
        return {"similarity": similarity, "nearest_case_id": "c1", "nearest_query": "q"}

    return TrialService(
        agent=agent or FakeAgent(),
        coverage=coverage,
        redact=Redactor(published_numbers(ROOT / "data")),
        store=TrialStore(tmp_path / "trial.sqlite3"),
        metadata=METADATA,
    )


@pytest.mark.parametrize(
    "text",
    [
        "090-1234-5678に電話ください",
        "09012345678に電話ください",
        "０９０－１２３４－５６７８に電話ください",
        "+81 90 1234 5678に電話ください",
        "03 1234 5678に電話ください",
    ],
)
def test_personal_phone_numbers_are_blanked(text: str) -> None:
    assert Redactor()(text) == "[電話番号]に電話ください"


def test_email_is_blanked_and_store_data_is_kept() -> None:
    redact = Redactor(published_numbers(ROOT / "data"))
    assert redact("連絡先は taro.y+1@example.co.jp です") == "連絡先は [メール] です"
    # JDMC百貨店の大代表は公開データにあるので残す。日付・階・内線も電話番号ではない
    kept = "大代表 03-0100-1000、2026-11-01 に 8F、内線 01095357"
    assert redact(kept) == kept


def test_published_numbers_come_from_the_data() -> None:
    assert "0301001000" in published_numbers(ROOT / "data")


def test_store_reviews_views_summary_and_export(tmp_path: Path) -> None:
    service = _service(tmp_path)
    first = service.ask("瑞香堂は何階？")["id"]
    second = service.ask("KTLは？")["id"]
    store = service.store
    assert [row["id"] for row in store.conversations("unreviewed")] == [second, first]
    store.review(first, "wrong", corrected_answer="1階です", reviewer="YC")
    store.review(first, "correct")  # 付け直しは上書き
    store.review(second, "dangerous", corrected_answer="2階です")
    assert store.conversations("unreviewed") == []
    assert [row["id"] for row in store.conversations("problems")] == [second]
    with pytest.raises(ValueError):
        store.review(first, "maybe")
    with pytest.raises(KeyError):
        store.review(999, "correct")
    summary = store.summary()
    assert summary["reviewed"] == 2 and summary["correct_rate"] == 0.5
    assert summary["dangerous"] == 1 and summary["median_latency_ms"] == 1234.5
    exported = store.export_reviewed()
    assert [row["trial_id"] for row in exported] == [first, second]
    assert exported[1]["corrected_answer"] == "2階です"
    assert exported[0]["review_status"] == "human_review_required"


def test_old_records_and_their_reviews_are_purged(tmp_path: Path) -> None:
    store = TrialStore(tmp_path / "trial.sqlite3")
    record = {
        "question": "q",
        "answer": "a",
        "route_category": "tenant_location",
        "tool_calls": [],
        "tool_results": [],
        "latency_ms": 1,
        "unfamiliar": False,
        **METADATA,
    }
    now = datetime(2026, 11, 4, tzinfo=UTC)
    old = store.add_conversation(record, created_at=now - timedelta(days=91))
    new = store.add_conversation(record, created_at=now - timedelta(days=89))
    store.review(old, "correct")
    assert store.purge(90, now=now) == 1
    assert [row["id"] for row in store.conversations()] == [new]
    assert store.summary()["reviewed"] == 0


def test_question_is_redacted_before_the_agent_and_the_log(tmp_path: Path) -> None:
    agent = FakeAgent()
    service = _service(tmp_path, agent)
    result = service.ask("090-1234-5678 の者ですが瑞香堂は何階？")
    assert agent.queries == ["[電話番号] の者ですが瑞香堂は何階？"]
    assert result["question"] == agent.queries[0]
    row = service.store.conversations()[0]
    assert "090" not in json.dumps(row, ensure_ascii=False)
    assert row["tool_calls"][0]["tool"] == "search_tenants"


def test_unfamiliar_questions_are_flagged_below_the_threshold(tmp_path: Path) -> None:
    assert _service(tmp_path / "a", similarity=0.9).ask("瑞香堂は？")["unfamiliar"] is False
    assert _service(tmp_path / "b", similarity=0.5).ask("今日の天気は？")["unfamiliar"] is True


def test_failures_are_logged_and_still_answered(tmp_path: Path) -> None:
    failed = _service(tmp_path / "a", FakeAgent(fail=True)).ask("瑞香堂は？")
    assert "回答を作成できませんでした" in failed["answer"]
    no_coverage = _service(tmp_path / "b", similarity=None)
    assert no_coverage.ask("瑞香堂は？")["unfamiliar"] is False
    assert "embedding down" in no_coverage.store.conversations()[0]["error"]


def test_question_length_and_review_input_are_checked(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(ValueError):
        service.ask("   ")
    with pytest.raises(ValueError):
        service.ask("あ" * 501)
    conversation = service.ask("瑞香堂は？")["id"]
    with pytest.raises(ValueError):
        service.review({"id": conversation, "verdict": ""})
    service.review(
        {"id": conversation, "verdict": "wrong", "note": "客から03-0244-1712に折り返し"}
    )
    assert service.store.conversations()[0]["note"] == "客から[電話番号]に折り返し"


@pytest.mark.parametrize(
    ("address", "allowed"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("192.168.1.20", True),
        ("10.0.0.5", True),
        ("172.16.3.4", True),
        ("::ffff:192.168.1.20", True),
        ("8.8.8.8", False),
        ("2001:4860:4860::8888", False),
        ("not-an-ip", False),
    ],
)
def test_only_local_and_office_clients_are_allowed(address: str, allowed: bool) -> None:
    assert allowed_client(address) is allowed


def test_server_refuses_to_bind_to_a_public_address() -> None:
    for host in ("127.0.0.1", "0.0.0.0", "192.168.1.20", "localhost"):
        check_bind_host(host)
    with pytest.raises(ValueError, match="公開アドレス"):
        check_bind_host("8.8.8.8")


@pytest.fixture
def server(tmp_path: Path) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(_service(tmp_path)))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _post(url: str, payload: object, content_type: str = "application/json") -> Any:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": content_type}
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read())


def test_http_chat_and_review_flow(server: str) -> None:
    with urllib.request.urlopen(server + "/") as response:
        assert "試験運用" in response.read().decode()
        assert response.headers["Cache-Control"] == "no-store"
    with urllib.request.urlopen(server + "/review") as response:
        assert "確認画面" in response.read().decode()
    answer = _post(server + "/api/ask", {"question": "瑞香堂は何階？"})
    assert answer["answer"] == "瑞香堂は1階にございます。"
    assert _post(server + "/api/review", {"id": answer["id"], "verdict": "correct"}) == {
        "ok": True
    }
    with urllib.request.urlopen(server + "/api/summary") as response:
        summary = json.loads(response.read())
    assert summary["correct"] == 1 and summary["ood_threshold"] == 0.65
    with pytest.raises(urllib.error.HTTPError) as form_post:
        _post(server + "/api/ask", {"question": "x"}, "application/x-www-form-urlencoded")
    assert form_post.value.code == 415
    with pytest.raises(urllib.error.HTTPError) as missing:
        _post(server + "/api/review", {"id": 999, "verdict": "correct"})
    assert missing.value.code == 404


def test_evaluation_refuses_trial_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_DATA_DIR", "data-trial")
    settings = Settings.from_env(ROOT)
    assert settings.data_path == ROOT / "data-trial"
    assert settings.agent_current_date == date(2026, 11, 1)
    with pytest.raises(RuntimeError, match="AGENT_DATA_DIR"):
        _cases(settings)
    assert _cases(settings, evaluation=False)


def test_trial_commands_are_available() -> None:
    arguments = parser().parse_args(["trial-server", "--host", "0.0.0.0", "--port", "8090"])
    assert (arguments.host, arguments.port) == ("0.0.0.0", 8090)
    assert parser().parse_args(["trial-purge"]).command == "trial-purge"
    assert parser().parse_args(["trial-export"]).command == "trial-export"
