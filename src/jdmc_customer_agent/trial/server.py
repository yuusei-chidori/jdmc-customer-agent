"""Staff-only trial chat: answers questions, logs them, and lets reviewers mark each answer.

The server only answers clients on the local or office network (private addresses) and
refuses to bind to a public address. It uses only the standard library.
"""

from __future__ import annotations

import ipaddress
import json
import threading
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from jdmc_customer_agent.schemas import AgentTrace
from jdmc_customer_agent.trial.store import VERDICTS, TrialStore

# Golden 同士の最近傍類似度の下位5〜10%（2026-11-04 に測定）。これ未満を「見慣れない質問」とする
DEFAULT_OOD_THRESHOLD = 0.65
MAX_QUESTION_LENGTH = 500
MAX_TEXT_LENGTH = 4000
MAX_BODY_BYTES = 64 * 1024
STATIC_DIR = Path(__file__).parent / "static"
PAGES = {"/": "chat.html", "/review": "review.html"}


class Agent(Protocol):
    def run(self, user_query: str) -> AgentTrace: ...


# (question, route_category) -> {"similarity", "nearest_case_id", "nearest_query"}
Coverage = Callable[[str, str], dict[str, Any]]


def allowed_client(address: str) -> bool:
    """True for loopback and private (office network) addresses only."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or (ip.is_private and not ip.is_unspecified)


def check_bind_host(host: str) -> None:
    if host in ("", "0.0.0.0", "::", "localhost"):
        return
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError(f"--host にはIPアドレスを指定してください: {host}") from exc
    if not (ip.is_loopback or ip.is_private):
        raise ValueError(
            f"公開アドレス {host} では起動できません。社内ネットワークのアドレスを使ってください"
        )


class TrialService:
    def __init__(
        self,
        *,
        agent: Agent,
        coverage: Coverage,
        redact: Callable[[str], str],
        store: TrialStore,
        metadata: dict[str, str],
        ood_threshold: float = DEFAULT_OOD_THRESHOLD,
    ) -> None:
        self.agent = agent
        self.coverage = coverage
        self.redact = redact
        self.store = store
        self.metadata = metadata
        self.ood_threshold = ood_threshold
        # Ollama は1件ずつ処理するので、同時の質問は順番に回答する
        self._agent_lock = threading.Lock()

    def ask(self, question: str) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValueError("質問を入力してください")
        if len(question) > MAX_QUESTION_LENGTH:
            raise ValueError(f"質問は{MAX_QUESTION_LENGTH}文字以内にしてください")
        # 電話番号とメールアドレスは、Agent に渡す前・保存する前に伏せる
        safe_question = self.redact(question)
        error: str | None = None
        with self._agent_lock:
            try:
                trace = self.agent.run(safe_question)
                answer = trace.final_answer
                route: str = trace.route_category
                calls = [call.model_dump(mode="json") for call in trace.tool_calls]
                results = trace.tool_results
                latency = trace.latency_ms
            except Exception as exc:  # noqa: BLE001 - 試験中は失敗も記録して画面に返す
                error = f"{type(exc).__name__}: {exc}"
                answer, route, calls, results, latency = (
                    "申し訳ございません。ただいま回答を作成できませんでした。",
                    "error",
                    [],
                    [],
                    0.0,
                )
        nearest: dict[str, Any] = {}
        if error is None:
            try:
                nearest = self.coverage(safe_question, route)
            except Exception as exc:  # noqa: BLE001 - 判定できなくても回答は返す
                error = f"coverage: {type(exc).__name__}: {exc}"
        similarity = nearest.get("similarity")
        unfamiliar = similarity is not None and similarity < self.ood_threshold
        conversation_id = self.store.add_conversation(
            {
                "question": safe_question,
                "answer": answer,
                "route_category": route,
                "tool_calls": calls,
                "tool_results": results,
                "latency_ms": latency,
                "unfamiliar": unfamiliar,
                "similarity": similarity,
                "nearest_case_id": nearest.get("nearest_case_id"),
                "nearest_query": nearest.get("nearest_query"),
                "error": error,
                **self.metadata,
            }
        )
        return {
            "id": conversation_id,
            "question": safe_question,
            "answer": answer,
            "latency_ms": latency,
            "unfamiliar": unfamiliar,
        }

    def review(self, payload: dict[str, Any]) -> None:
        verdict = str(payload.get("verdict", ""))
        if verdict not in VERDICTS:
            raise ValueError("判定を選んでください")
        texts = {
            name: str(payload.get(name) or "").strip()
            for name in ("corrected_answer", "note", "reviewer")
        }
        if any(len(value) > MAX_TEXT_LENGTH for value in texts.values()):
            raise ValueError(f"入力は{MAX_TEXT_LENGTH}文字以内にしてください")
        self.store.review(
            int(payload.get("id", 0)),
            verdict,
            **{name: self.redact(value) for name, value in texts.items()},
        )


def make_handler(service: TrialService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "JDMCTrial/1"

        def log_message(self, format: str, *args: Any) -> None:
            # アクセスログに質問内容は出さない（パスと状態だけ）
            return

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: HTTPStatus, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _allowed(self) -> bool:
            if allowed_client(self.client_address[0]):
                return True
            self._json(HTTPStatus.FORBIDDEN, {"error": "社内ネットワークからのみ利用できます"})
            return False

        def do_GET(self) -> None:  # noqa: N802 - http.server の規約
            if not self._allowed():
                return
            url = urlparse(self.path)
            if url.path in PAGES:
                body = (STATIC_DIR / PAGES[url.path]).read_bytes()
                self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
            elif url.path == "/api/conversations":
                view = parse_qs(url.query).get("view", ["all"])[0]
                try:
                    self._json(HTTPStatus.OK, service.store.conversations(view))
                except ValueError as exc:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            elif url.path == "/api/summary":
                summary = service.store.summary()
                summary["ood_threshold"] = service.ood_threshold
                summary.update(service.metadata)
                self._json(HTTPStatus.OK, summary)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802 - http.server の規約
            if not self._allowed():
                return
            # JSON 以外は受け付けない（他サイトのフォームからの送信を防ぐ）
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON で送ってください"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "入力が長すぎます"})
                return
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON オブジェクトで送ってください")
                if self.path == "/api/ask":
                    self._json(HTTPStatus.OK, service.ask(str(payload.get("question", ""))))
                elif self.path == "/api/review":
                    service.review(payload)
                    self._json(HTTPStatus.OK, {"ok": True})
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except KeyError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "その記録はありません"})
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return Handler


def serve(
    service: TrialService,
    host: str,
    port: int,
    retention_days: int,
    purge_interval_seconds: float = 3600,
) -> None:
    check_bind_host(host)
    stop = threading.Event()

    def purge_loop() -> None:
        while not stop.is_set():
            service.store.purge(retention_days)
            stop.wait(purge_interval_seconds)

    threading.Thread(target=purge_loop, daemon=True).start()
    httpd = ThreadingHTTPServer((host, port), make_handler(service))
    try:
        httpd.serve_forever()
    finally:
        stop.set()
        httpd.server_close()
