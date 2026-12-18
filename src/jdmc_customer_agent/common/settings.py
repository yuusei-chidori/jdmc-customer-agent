from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path


def _optional_float(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    return float(value)


def _current_date(value: str) -> date:
    # 試験運用では "today" で実際の日付を使う。評価は Golden の基準日に固定する
    return date.today() if value.strip().lower() == "today" else date.fromisoformat(value)


def validate_model_id(value: str, source: str = "Agent Model") -> str:
    model = value.strip()
    if not model:
        raise ValueError(f"{source}は空にできません")
    if any(character.isspace() for character in model):
        raise ValueError(f"{source}に空白は使用できません: {model!r}")
    return model


@dataclass(frozen=True, slots=True)
class Settings:
    root_dir: Path
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_timeout_seconds: float = 300.0
    agent_model: str = "gemma4:26b"
    judge_model: str = "qwen3:1.7b"
    golden_generator_model: str = "qwen3:1.7b"
    improver_model: str = "gpt-oss:20b"
    embedding_provider: str = "ollama"
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_dimensions: int = 1024
    online_top_k: int = 3
    ood_threshold: float | None = None
    agent_current_date: date = date(2026, 11, 1)
    # 回答に使うデータの場所（root_dir からの相対）。評価は data/ のみ
    agent_data_dir: str = "data"
    trial_log_dir: str = "trial-logs"
    trial_retention_days: int = 90

    @classmethod
    def from_env(cls, root_dir: Path | None = None) -> Settings:
        root = root_dir or Path.cwd()
        return cls(
            root_dir=root,
            llm_provider=os.getenv("LLM_PROVIDER", "ollama"),
            ollama_base_url=os.getenv(
                "OLLAMA_BASE_URL", "http://host.docker.internal:11434"
            ).rstrip("/"),
            ollama_timeout_seconds=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "300")),
            agent_model=validate_model_id(
                os.getenv("AGENT_MODEL", "gemma4:26b"), "AGENT_MODEL"
            ),
            judge_model=os.getenv("JUDGE_MODEL", "qwen3:1.7b"),
            golden_generator_model=os.getenv("GOLDEN_GENERATOR_MODEL", "qwen3:1.7b"),
            improver_model=os.getenv("IMPROVER_MODEL", "gpt-oss:20b"),
            embedding_provider=os.getenv("EMBEDDING_PROVIDER", "ollama"),
            embedding_model=os.getenv("EMBEDDING_MODEL", "qwen3-embedding:0.6b"),
            embedding_dimensions=int(os.getenv("EMBEDDING_DIMENSIONS", "1024")),
            online_top_k=int(os.getenv("ONLINE_TOP_K", "3")),
            ood_threshold=_optional_float(os.getenv("OOD_THRESHOLD")),
            agent_current_date=_current_date(os.getenv("AGENT_CURRENT_DATE", "2026-11-01")),
            agent_data_dir=os.getenv("AGENT_DATA_DIR", "data"),
            trial_log_dir=os.getenv("TRIAL_LOG_DIR", "trial-logs"),
            trial_retention_days=int(os.getenv("TRIAL_RETENTION_DAYS", "90")),
        )

    @property
    def data_path(self) -> Path:
        return self.root_dir / self.agent_data_dir

    def with_agent_model(self, model: str | None) -> Settings:
        if model is None:
            return self
        return replace(self, agent_model=validate_model_id(model, "--model"))
