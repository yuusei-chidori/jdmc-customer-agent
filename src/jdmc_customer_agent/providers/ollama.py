from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from jdmc_customer_agent.providers.base import Usage


class ProviderError(RuntimeError):
    pass


# gpt-ossは推論を無効化できず、think=falseでも空応答になるため最小レベルを指定する
_THINK_LEVEL_FAMILIES = {"gptoss": "low"}
_THINK_END = "</think>"


class OllamaProvider:
    def __init__(
        self,
        base_url: str,
        timeout: float = 120.0,
        temperature: float = 0.0,
        seed: int = 42,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.options = {"temperature": temperature, "seed": seed}
        self._think_settings: dict[str, bool | str | None] = {}

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        request = Request(
            f"{self.base_url}{endpoint}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return dict(json.load(response))
        except TimeoutError as exc:
            raise ProviderError(
                f"Ollama推論が{self.timeout:g}秒でtimeoutしました: {self.base_url}"
            ) from exc
        except (HTTPError, URLError) as exc:
            raise ProviderError(f"Ollamaへの接続に失敗しました: {self.base_url}") from exc

    def _get(self, endpoint: str) -> dict[str, Any]:
        request = Request(f"{self.base_url}{endpoint}", method="GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return dict(json.load(response))
        except TimeoutError as exc:
            raise ProviderError(
                f"Ollama metadata取得が{self.timeout:g}秒でtimeoutしました: {self.base_url}"
            ) from exc
        except (HTTPError, URLError) as exc:
            raise ProviderError(f"Ollamaへの接続に失敗しました: {self.base_url}") from exc

    def server_version(self) -> str | None:
        """Ollama本体の版。同じModelでも版が変わると回答の言い回しが変わるため記録する。"""
        version = self._get("/api/version").get("version")
        return str(version) if version else None

    def model_metadata(self, model: str) -> dict[str, str | int | bool | None]:
        result = self._get("/api/tags")
        models = result.get("models")
        if not isinstance(models, list):
            raise ProviderError("Ollama model metadata応答が不正です")
        for item in models:
            if not isinstance(item, dict) or item.get("name") != model:
                continue
            details = item.get("details")
            details = details if isinstance(details, dict) else {}
            return {
                "requested_model_id": model,
                "resolved_model_id": str(item.get("model") or item["name"]),
                "digest": str(item["digest"]) if item.get("digest") else None,
                "resolved_model_digest": str(item["digest"])
                if item.get("digest")
                else None,
                "quantization": str(details["quantization_level"])
                if details.get("quantization_level")
                else None,
                "parent_model": str(details["parent_model"])
                if details.get("parent_model")
                else None,
                "parameter_size": str(details["parameter_size"])
                if details.get("parameter_size")
                else None,
                "size_bytes": int(item["size"]) if item.get("size") is not None else None,
                "captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "provenance": "runtime_captured",
                "verified_against_run": True,
            }
        raise ProviderError(f"OllamaにModelがありません: {model}")

    def think_setting(self, model: str) -> bool | str | None:
        """Thinking対応Modelは推論を止める。非対応Modelにthinkを送るとOllamaがerrorを返す。"""
        if model not in self._think_settings:
            shown = self._post("/api/show", {"model": model})
            capabilities = shown.get("capabilities")
            details = shown.get("details")
            family = details.get("family") if isinstance(details, dict) else None
            setting: bool | str | None = None
            if isinstance(capabilities, list) and "thinking" in capabilities:
                setting = _THINK_LEVEL_FAMILIES.get(str(family), False)
            self._think_settings[model] = setting
        return self._think_settings[model]

    def generate(
        self, *, model: str, prompt: str, json_schema: dict[str, object] | None = None
    ) -> tuple[str, Usage]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": self.options,
        }
        think = self.think_setting(model)
        if think is not None:
            payload["think"] = think
        if json_schema:
            payload["format"] = json_schema
        result = self._post("/api/chat", payload)
        message = result.get("message")
        message = message if isinstance(message, dict) else {}
        content = str(message.get("content") or "")
        if _THINK_END in content:
            # qwen3:30b は think=false でも推論を本文に書き、</think> の後に回答を続ける
            content = content.rsplit(_THINK_END, 1)[1].lstrip()
        if not content.strip() and json_schema:
            # 構造化出力がthinking側へ出力されるModelがあるため、JSON要求時だけ補完する
            content = str(message.get("thinking") or "")
        return content, Usage(
            input_tokens=int(result.get("prompt_eval_count", 0)),
            output_tokens=int(result.get("eval_count", 0)),
        )

    def embed(self, *, model: str, texts: list[str]) -> list[list[float]]:
        result = self._post("/api/embed", {"model": model, "input": texts})
        embeddings = result.get("embeddings")
        if not isinstance(embeddings, list):
            raise ProviderError("OllamaのEmbedding応答が不正です")
        return [[float(value) for value in vector] for vector in embeddings]
