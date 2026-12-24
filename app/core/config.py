"""Application settings loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ShopPilot AI - Áo thun Lê Lan"
    shop_name: str = "Áo thun Lê Lan"
    env: str = "development"

    # Database (SQLite local by default; swap URL to use Supabase/PostgreSQL)
    database_url: str = "sqlite+aiosqlite:///./shoppilot.db"

    # Gemini API
    gemini_api_key: str = ""
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_agent_model: str = "gemini-helium"
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_decision_model: str = "gemini-decision-2"
    embedding_dim: int = 768
    use_decision_api: bool = False

    # Guardrails & Automation
    auto_reply_confidence_threshold: float = 0.90
    human_takeover_pause_minutes: int = 30
    semantic_cache_threshold: float = 0.92
    stock_reserve_minutes: int = 15

    # Facebook Fanpage (Live + Messenger)
    fb_verify_token: str = "shoppilot_lelan_verify_2026"
    fb_app_secret: str = ""
    fb_page_access_token: str = ""
    fb_page_id: str = "100088554111242"

    @property
    def has_gemini_key(self) -> bool:
        return bool(self.gemini_api_key and self.gemini_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
