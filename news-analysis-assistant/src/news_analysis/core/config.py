"""Application settings and YAML model-routing configuration loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_project_root() -> Path:
    """Resolve the news-analysis-assistant project root from this module path."""
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ModelConfig:
    """Model provider and model name loaded from config/models.yaml."""

    provider: str
    model: str
    config_path: Path
    api_model: str | None = None
    base_url: str | None = None
    fallback_provider: str | None = None
    fallback_model: str | None = None
    fallback_api_model: str | None = None
    fallback_base_url: str | None = None


@dataclass(frozen=True)
class EmbeddingConfig:
    """Embedding provider and model name loaded from config/models.yaml."""

    provider: str
    model: str
    config_path: Path
    configured: bool = False


class Settings(BaseSettings):
    """Runtime settings for the News Analysis Assistant."""

    model_config = SettingsConfigDict(
        env_prefix="NEWS_ANALYSIS_",
        env_file=str(_default_project_root() / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{_default_project_root() / 'news_analysis.db'}"
    cors_allowed_origins: str = Field(default="", validation_alias="CORS_ALLOWED_ORIGINS")
    models_config_path: Path = _default_project_root() / "config" / "models.yaml"
    frontend_dist_dir: Path | None = Field(default=None, validation_alias="FRONTEND_DIST_DIR")
    http_timeout_seconds: float = 15.0
    report_cost_cap_usd: float = Field(default=0.15, gt=0.0, le=100.0, validation_alias="REPORT_COST_CAP_USD")
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    zai_api_key: SecretStr | None = Field(default=None, validation_alias="ZAI_API_KEY")
    qwen_api_key: SecretStr | None = Field(default=None, validation_alias="DASHSCOPE_API_KEY")
    groq_api_key: SecretStr | None = Field(default=None, validation_alias="GROQ_API_KEY")
    groq_fallback_api_key: SecretStr | None = Field(default=None, validation_alias="GROQ_FALLBACK_API_KEY")
    google_factcheck_api_key: SecretStr | None = Field(default=None, validation_alias="GOOGLE_FACTCHECK_API_KEY")


def _load_yaml_mapping(config_path: Path | str | None = None) -> tuple[Path, dict]:
    path = Path(config_path) if config_path is not None else Settings().models_config_path
    if not path.is_file():
        raise FileNotFoundError(f"Model configuration file not found: {path}")

    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)

    if not isinstance(raw, dict):
        raise ValueError(f"Model configuration in {path} must be a YAML mapping.")

    return path, raw


def load_model_config(config_path: Path | str | None = None) -> ModelConfig:
    """Load provider and model routing configuration from YAML.

    All model calls must obtain provider and model names through this loader
    rather than hardcoding them in business logic.
    """
    path, raw = _load_yaml_mapping(config_path)

    provider = str(raw.get("provider", "")).strip()
    model = str(raw.get("model", "")).strip()
    if not provider or not model:
        raise ValueError(
            f"Model configuration in {path} must define non-empty 'provider' and 'model' keys."
        )

    api_model = str(raw.get("api_model", "")).strip() or None
    base_url = str(raw.get("base_url", "")).strip() or None
    fallback = raw.get("fallback")
    if fallback is not None and not isinstance(fallback, dict):
        raise ValueError(f"Fallback model configuration in {path} must be a YAML mapping.")
    fallback = fallback or {}
    fallback_provider = str(fallback.get("provider", "")).strip() or None
    fallback_model = str(fallback.get("model", "")).strip() or None
    if bool(fallback_provider) != bool(fallback_model):
        raise ValueError(f"Fallback configuration in {path} must define both 'provider' and 'model'.")
    return ModelConfig(
        provider=provider,
        model=model,
        config_path=path,
        api_model=api_model,
        base_url=base_url,
        fallback_provider=fallback_provider,
        fallback_model=fallback_model,
        fallback_api_model=str(fallback.get("api_model", "")).strip() or None,
        fallback_base_url=str(fallback.get("base_url", "")).strip() or None,
    )


def load_embedding_config(config_path: Path | str | None = None) -> EmbeddingConfig:
    """Load embedding provider and model routing configuration from config/models.yaml.

    Reads an optional `embeddings:` (or `embedding:`) mapping if present; otherwise
    falls back to the top-level `provider` and `model` values with `configured=False`
    so callers never hardcode model names or invent an embedding endpoint.
    """
    path, raw = _load_yaml_mapping(config_path)

    emb_section = raw.get("embeddings")
    if emb_section is None:
        emb_section = raw.get("embedding")

    if emb_section is not None:
        if not isinstance(emb_section, dict):
            raise ValueError(
                f"Embedding configuration in {path} must be a YAML mapping with 'provider' and 'model'."
            )
        provider = str(emb_section.get("provider", raw.get("provider", ""))).strip()
        model = str(emb_section.get("model", "")).strip()
        if not provider or not model:
            raise ValueError(
                f"Embedding configuration in {path} must define non-empty 'provider' and 'model' keys."
            )
        return EmbeddingConfig(
            provider=provider,
            model=model,
            config_path=path,
            configured=True,
        )

    base = load_model_config(path)
    return EmbeddingConfig(
        provider=base.provider,
        model=base.model,
        config_path=path,
        configured=False,
    )
