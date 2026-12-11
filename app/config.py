from datetime import time
import json
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite:///./data/trading_agent.db"
    app_mode: Literal["demo", "research"] = "demo"
    market_data_provider: Literal["mock", "ib_gateway", "ibkr_mcp"] = "mock"
    news_provider: Literal["mock", "rss", "api", "search"] = "mock"
    rss_urls: str = ""
    news_api_url: str = ""
    news_api_key: str = ""
    qwen_api_key: str = ""
    qwen_base_url: str = ""
    qwen_classifier_model: str = ""
    qwen_research_model: str = ""
    gemini_api_key: str = ""
    gemini_model: str = ""
    muse_mode: Literal["mock", "manual"] = "manual"
    ib_host: str = "127.0.0.1"
    ib_port: int = 4002
    ib_client_id: int = 10
    ib_paper_account: str = ""
    ib_market_data_type: int = Field(1, ge=1, le=4)
    enable_live_trading: bool = False
    smtp_host: str = ""
    smtp_port: int = Field(465, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @model_validator(mode="after")
    def paper_only(self):
        if self.enable_live_trading:
            raise ValueError("This application supports paper execution only")
        return self


env = Environment()


class Settings(BaseModel):
    model_config = {"extra": "forbid", "allow_inf_nan": False}
    watchlist: dict[str, str] = Field(default_factory=lambda: {"NVDA": "XLK", "MSFT": "XLK", "XOM": "XLE"})
    monitoring: bool = True
    kill_switch: bool = False
    pause_proposals: bool = False
    monitor_interval_seconds: int = Field(300, ge=30, le=3600)
    entry_start_time: time = time(9, 30)
    entry_end_time: time = time(11)
    max_data_age_seconds: int = Field(480, ge=60)
    paper_initial_equity: float = Field(15000, gt=0)
    max_positions: int = Field(8, ge=1)
    risk_per_trade_pct: float = Field(0.5, gt=0, le=100)
    max_daily_loss_pct: float = Field(2, gt=0, le=100)
    max_position_pct: float = Field(25, gt=0, le=100)
    max_sector_pct: float = Field(40, gt=0, le=100)
    max_open_risk_pct: float = Field(4, gt=0, le=100)
    default_reward_risk_ratio: float = Field(2, gt=0)
    atr_multiple: float = Field(1, gt=0)
    fee: float = Field(0.50, ge=0)
    slippage_bps: float = Field(5, ge=0, lt=10000)
    stop_first: bool = True
    enable_automatic_paper_trading: bool = False
    priority_weights: tuple[float, float, float, float, float] = (.25, .25, .20, .15, .15)
    classify_threshold: int = Field(40, ge=0, le=100)
    deep_threshold: int = Field(70, ge=0, le=100)
    max_deep_research_tasks_per_day: int = Field(5, ge=0)
    max_classifications: int = Field(30, ge=0)
    emergency_reserve: int = Field(1, ge=0)
    weekly_token_budget: int = Field(50000, ge=0)
    daily_cost_budget: float = Field(2, ge=0)
    estimated_cost_per_1m_tokens: float = Field(0, ge=0)
    cooldown_minutes: int = Field(30, ge=0)
    news_overlap_minutes: int = Field(60, ge=0)
    research_retries: int = Field(2, ge=1, le=5)
    enable_qwen: bool = False
    enable_email_notifications: bool = False
    enable_telegram_notifications: bool = False
    enable_gemini: bool = False
    enable_fallback: bool = False
    qwen_classifier_model: str = ""
    qwen_research_model: str = ""
    gemini_model: str = ""
    relative_volume: float = Field(1.5, gt=0)
    minimum_momentum: float = 0
    minimum_relative_strength: float = 0
    consolidation_width: float = Field(.08, gt=0)
    breakout_bars: int = Field(20, ge=5, le=50)

    @model_validator(mode="after")
    def validate_ranges(self):
        if self.entry_start_time >= self.entry_end_time:
            raise ValueError("Entry start must precede entry end")
        if self.classify_threshold >= self.deep_threshold:
            raise ValueError("Classification threshold must precede deep research threshold")
        if min(self.priority_weights) < 0 or abs(sum(self.priority_weights) - 1) > 1e-6:
            raise ValueError("Priority weights must be nonnegative and total one")
        if not self.watchlist or len(self.watchlist) > 30:
            raise ValueError("Supply 1 to 30 watchlist symbols")
        if any(not x.replace(".", "").isalnum() or x != x.upper() or len(x) > 10
               for x in (*self.watchlist, *self.watchlist.values())):
            raise ValueError("Use uppercase US symbols")
        return self


def defaults():
    from dotenv import dotenv_values
    from os import environ

    values = {**dotenv_values(".env"), **environ}
    overrides = {key: values[key.upper()] for key in Settings.model_fields
                 if key.upper() in values and values[key.upper()] not in (None, "")}
    for name in ("watchlist", "priority_weights"):
        if name in overrides:
            overrides[name] = json.loads(overrides[name])
    return Settings.model_validate(overrides)
