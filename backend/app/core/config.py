"""Centralised, typed configuration.

Operational defaults here are engineering settings, not academically established values
(product spec section 8). Model IDs are deliberately left empty by default: a run must name
its models explicitly, and experiment configs freeze them (Stage 4/5).
"""
from __future__ import annotations

from enum import Enum
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderName(str, Enum):
    GEMINI = "gemini"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class Component(str, Enum):
    """LLM-using components; each may override the global provider/model."""

    ANALYZER = "analyzer"
    TUTOR = "tutor"
    SUMMARY = "summary"
    DIRECT_UPDATE = "direct_update"
    PILOT_ANNOTATOR = "pilot_annotator"


class UnsupportedParamPolicy(str, Enum):
    ERROR = "error"    # refuse the request (default: nothing silently diverges between conditions)
    RECORD = "record"  # drop the parameter and record it on the result


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_port: int = 8080

    llm_provider: ProviderName = ProviderName.GEMINI

    gemini_api_key: SecretStr | None = None
    gemini_model: str = ""
    openai_api_key: SecretStr | None = None
    openai_model: str = ""
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = ""

    analyzer_provider: ProviderName | None = None
    analyzer_model: str = ""
    tutor_provider: ProviderName | None = None
    tutor_model: str = ""
    summary_provider: ProviderName | None = None
    summary_model: str = ""
    direct_update_provider: ProviderName | None = None
    direct_update_model: str = ""
    pilot_annotator_provider: ProviderName | None = None
    pilot_annotator_model: str = ""

    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_retry_base_seconds: float = 1.0
    # D-070: minimum seconds between call attempts per provider (free-tier per-minute quotas); 0 = off
    llm_min_interval_seconds: float = 0.0
    unsupported_param_policy: UnsupportedParamPolicy = UnsupportedParamPolicy.ERROR

    analyzer_max_output_tokens: int = 4096
    tutor_max_output_tokens: int = 2048
    analyzer_temperature: float | None = 0.0
    tutor_temperature: float | None = 0.3

    mastery_policy_version: str = "v1"
    mastery_window_size: int = 2
    prerequisite_max_depth: int = 2
    recent_dialogue_exchanges: int = 3

    database_url: str = "postgresql+psycopg://learntrack:learntrack@localhost:5432/learntrack"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")

    auth_secret: SecretStr = SecretStr("")

    datasets_dir: str = Field(default="../datasets", description="Path to repository datasets/ folder")

    @field_validator(
        "analyzer_provider", "tutor_provider", "summary_provider", "direct_update_provider",
        "pilot_annotator_provider", "analyzer_temperature", "tutor_temperature",
        "gemini_api_key", "openai_api_key", "anthropic_api_key",
        mode="before",
    )
    @classmethod
    def _empty_is_none(cls, v):
        """An empty value in .env means 'not set' (e.g. TUTOR_TEMPERATURE= for Anthropic models)."""
        return None if isinstance(v, str) and v.strip() == "" else v

    def api_key_for(self, provider: ProviderName) -> SecretStr | None:
        return {
            ProviderName.GEMINI: self.gemini_api_key,
            ProviderName.OPENAI: self.openai_api_key,
            ProviderName.ANTHROPIC: self.anthropic_api_key,
        }[provider]

    def global_model_for(self, provider: ProviderName) -> str:
        return {
            ProviderName.GEMINI: self.gemini_model,
            ProviderName.OPENAI: self.openai_model,
            ProviderName.ANTHROPIC: self.anthropic_model,
        }[provider]

    def resolve(self, component: Component) -> tuple[ProviderName, str]:
        """Component override if set, else inherit global provider and that provider's model."""
        provider = getattr(self, f"{component.value}_provider") or self.llm_provider
        model = getattr(self, f"{component.value}_model") or self.global_model_for(provider)
        return provider, model


@lru_cache
def get_settings() -> Settings:
    return Settings()
