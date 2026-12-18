from __future__ import annotations

import pytest

from jdmc_customer_agent.providers.ollama import OllamaProvider, ProviderError


def test_model_metadata_uses_exact_registered_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    monkeypatch.setattr(
        provider,
        "_get",
        lambda endpoint: {
            "models": [
                {
                    "name": "LiquidAI/lfm2.5-1.2b-instruct:latest",
                    "digest": "a" * 64,
                    "details": {
                        "quantization_level": "Q4_K_M",
                        "parent_model": "LiquidAI/lfm2.5-1.2b-instruct:q4_k_m",
                    },
                }
            ]
        },
    )
    metadata = provider.model_metadata("LiquidAI/lfm2.5-1.2b-instruct:latest")
    captured_at = metadata.pop("captured_at")
    assert isinstance(captured_at, str) and captured_at.endswith("Z")
    assert metadata == {
        "requested_model_id": "LiquidAI/lfm2.5-1.2b-instruct:latest",
        "resolved_model_id": "LiquidAI/lfm2.5-1.2b-instruct:latest",
        "digest": "a" * 64,
        "resolved_model_digest": "a" * 64,
        "quantization": "Q4_K_M",
        "parent_model": "LiquidAI/lfm2.5-1.2b-instruct:q4_k_m",
        "parameter_size": None,
        "size_bytes": None,
        "provenance": "runtime_captured",
        "verified_against_run": True,
    }


def test_model_metadata_preserves_missing_optional_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    monkeypatch.setattr(
        provider,
        "_get",
        lambda endpoint: {
            "models": [{"name": "model:latest", "digest": "b" * 64}]
        },
    )
    metadata = provider.model_metadata("model:latest")
    assert metadata["digest"] == "b" * 64
    assert metadata["quantization"] is None
    assert metadata["parameter_size"] is None
    assert metadata["size_bytes"] is None
    assert metadata["parent_model"] is None


def test_model_metadata_does_not_fall_back_to_another_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    monkeypatch.setattr(
        provider,
        "_get",
        lambda endpoint: {
            "models": [{"name": "model:latest", "digest": "a" * 64, "details": {}}]
        },
    )
    with pytest.raises(ProviderError, match="Modelがありません"):
        provider.model_metadata("model:q4_k_m")


def _fake_post(
    shown: dict[str, object], reply: dict[str, object], sent: list[tuple[str, dict[str, object]]]
) -> object:
    def post(endpoint: str, payload: dict[str, object]) -> dict[str, object]:
        sent.append((endpoint, payload))
        return shown if endpoint == "/api/show" else reply

    return post


@pytest.mark.parametrize(
    ("capabilities", "family", "expected"),
    [
        (["completion", "thinking"], "qwen3", False),
        (["completion", "thinking"], "gptoss", "low"),
        (["completion"], "granite", None),
    ],
)
def test_generate_uses_chat_with_model_specific_think(
    monkeypatch: pytest.MonkeyPatch,
    capabilities: list[str],
    family: str,
    expected: bool | str | None,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    sent: list[tuple[str, dict[str, object]]] = []
    reply = {"message": {"content": "回答"}, "prompt_eval_count": 3, "eval_count": 2}
    shown = {"capabilities": capabilities, "details": {"family": family}}
    monkeypatch.setattr(provider, "_post", _fake_post(shown, reply, sent))
    text, usage = provider.generate(model="m", prompt="質問")
    provider.generate(model="m", prompt="質問")
    assert text == "回答"
    assert (usage.input_tokens, usage.output_tokens) == (3, 2)
    assert [endpoint for endpoint, _ in sent].count("/api/show") == 1
    chat = next(payload for endpoint, payload in sent if endpoint == "/api/chat")
    assert chat["messages"] == [{"role": "user", "content": "質問"}]
    assert chat["options"] == {"temperature": 0.0, "seed": 42}
    assert chat.get("think") == expected
    assert ("think" in chat) is (expected is not None)


def test_generate_reads_json_from_thinking_when_content_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    sent: list[tuple[str, dict[str, object]]] = []
    reply = {"message": {"content": "", "thinking": '{"a": 1}'}}
    shown = {"capabilities": ["thinking"], "details": {"family": "qwen3moe"}}
    monkeypatch.setattr(provider, "_post", _fake_post(shown, reply, sent))
    text, _ = provider.generate(model="m", prompt="p", json_schema={"type": "object"})
    assert text == '{"a": 1}'


def test_generate_never_returns_thinking_as_free_text_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    sent: list[tuple[str, dict[str, object]]] = []
    reply = {"message": {"content": "", "thinking": "内部の推論"}}
    monkeypatch.setattr(provider, "_post", _fake_post({"capabilities": []}, reply, sent))
    text, _ = provider.generate(model="m", prompt="p")
    assert text == ""


def test_generate_drops_reasoning_leaked_into_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider("http://ollama.test")
    sent: list[tuple[str, dict[str, object]]] = []
    reply = {"message": {"content": "Okay, let's see.\n</think>\n\n1階です。"}}
    shown = {"capabilities": ["thinking"], "details": {"family": "qwen3moe"}}
    monkeypatch.setattr(provider, "_post", _fake_post(shown, reply, sent))
    text, _ = provider.generate(model="m", prompt="p")
    assert text == "1階です。"


def test_server_version_reads_the_version_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OllamaProvider("http://ollama.test")
    calls: list[str] = []

    def fake_get(endpoint: str) -> dict[str, str]:
        calls.append(endpoint)
        return {"version": "0.40.18"}

    monkeypatch.setattr(provider, "_get", fake_get)
    assert provider.server_version() == "0.40.18"
    assert calls == ["/api/version"]
