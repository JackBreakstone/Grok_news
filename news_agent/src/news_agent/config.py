from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel


class AppConfig(BaseModel):
    timezone: str = "UTC+3"
    database: str = "data/news_agent.sqlite"
    output: str = "obzor.md"
    llm_provider: str = "mock"
    llm_model: str = "grok-4"
    llm_base_url: str = "https://api.x.ai/v1"
    llm_api_key: str = ""
    activate_candidates: bool = False
    ingestion_mode: str = "fixtures"
    fixtures_path: str = ""
    http_timeout: float = 20
    rate_limit_rps: float = 0.5
    user_agent: str = "news-agent/1.0 (research; respects robots.txt; does not bypass paywalls)"
    respect_robots: bool = True
    max_items_per_source: int = 20
    x_bearer_token: str = ""
    log_level: str = "INFO"
    include_out_of_period: bool = True
    cluster_threshold: float = 0.72


def load_config(path: str | None) -> AppConfig:
    data: dict = {}
    if path and Path(path).exists():
        loaded = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"config must be a mapping: {path}")
        data = loaded
    cfg = AppConfig.model_validate(data)
    cfg.llm_api_key = os.environ.get("NEWS_AGENT_LLM_API_KEY", cfg.llm_api_key)
    cfg.llm_base_url = os.environ.get("NEWS_AGENT_LLM_BASE_URL", cfg.llm_base_url)
    cfg.x_bearer_token = os.environ.get("NEWS_AGENT_X_BEARER_TOKEN", cfg.x_bearer_token)
    return cfg
