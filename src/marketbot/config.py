"""Runtime settings (from environment / .env) and source definitions (from YAML)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from marketbot.models import Kind


class Settings(BaseSettings):
    """All tunables. Every field can be set as an upper-case env var, e.g. MIN_IMPACT_SCORE=9."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Secrets
    anthropic_api_key: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    # LLM
    anthropic_model: str = "claude-haiku-5-5"
    llm_batch_size: int = 15
    llm_input_price_per_mtok: float = 0.10  # USD, used for the cost estimate / budget guard
    llm_output_price_per_mtok: float = 0.50
    daily_llm_budget_usd: float = 0.30  # hard stop for LLM calls once reached

    # Alerting policy
    min_impact_score: int = 8
    trump_min_impact_score: int = 7
    max_alerts_per_day: int = 8  # beyond this only 10/10 events get through
    max_item_age_minutes: int = 180
    quiet_hours: str = ""  # e.g. "23-07": alerts are still sent, but silently
    heartbeat_hour: int | None = 9  # daily "still alive" summary; empty to disable
    timezone: str = "Europe/Madrid"

    # Operations
    poll_interval_seconds: int = 300
    source_failure_alert_cycles: int = 12  # warn after ~1 h of consecutive failures
    http_user_agent: str = "market-alert-bot/0.1 (personal news alert bot)"
    db_path: Path = Path("data/marketbot.db")
    sources_file: Path = Path("config/sources.yaml")
    log_level: str = "INFO"

    @field_validator("heartbeat_hour", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def quiet_hour_range(self) -> tuple[int, int] | None:
        if not self.quiet_hours.strip():
            return None
        start, end = (int(x) for x in self.quiet_hours.split("-"))
        return start, end

    def is_quiet(self, local_hour: int) -> bool:
        window = self.quiet_hour_range()
        if window is None:
            return False
        start, end = window
        if start <= end:
            return start <= local_hour < end
        return local_hour >= start or local_hour < end  # wraps past midnight


class SourceConfig(BaseModel):
    name: str
    type: Literal["rss", "google_news", "truthsocial"]
    kind: Kind = Kind.NEWS
    enabled: bool = True
    url: str | None = None  # rss
    query: str | None = None  # google_news
    handle: str | None = None  # truthsocial
    account_id: str | None = None  # truthsocial (skips the lookup call)
    external_id_field: str | None = None  # rss: entry field holding a cross-source id
    external_id_prefix: str = ""

    @model_validator(mode="after")
    def _check_required_fields(self) -> SourceConfig:
        required = {"rss": "url", "google_news": "query", "truthsocial": "handle"}[self.type]
        if not getattr(self, required):
            raise ValueError(f"source '{self.name}' of type {self.type} needs '{required}'")
        return self


def load_source_configs(path: Path) -> list[SourceConfig]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    configs = [SourceConfig.model_validate(raw) for raw in data.get("sources", [])]
    return [c for c in configs if c.enabled]
