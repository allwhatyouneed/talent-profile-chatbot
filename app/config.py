"""Central configuration, loaded from environment / .env.

All tunables live here so the rest of the codebase never reads os.environ directly.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- LLM ---
    # Which provider drives the agent loop: "gemini" (default) or "anthropic".
    llm_provider: str = "gemini"
    max_tokens: int = 2048

    # Anthropic (Claude) — used when llm_provider == "anthropic"
    anthropic_api_key: str = ""
    # claude-opus-4-8 is the most capable; claude-sonnet-4-6 is a cheaper swap.
    model: str = "claude-opus-4-8"

    # Google Gemini — used when llm_provider == "gemini"
    # Get a key from Google AI Studio: https://aistudio.google.com/apikey
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"  # or gemini-2.5-pro for higher quality

    # --- Identity (shown to recruiters / used in the system prompt) ---
    owner_name: str = "Abhinav Kotnala"
    owner_role: str = "Data & AI Engineer"
    owner_email: str = "abhi.kotnala@gmail.com"
    owner_timezone: str = "Europe/London"

    # --- RAG / vector store ---
    cv_dir: Path = ROOT / "data" / "cv"
    notes_dir: Path = ROOT / "data" / "notes"
    chroma_dir: Path = ROOT / "data" / "chroma"
    collection_name: str = "talent_profile"
    chunk_size: int = 900          # characters per chunk
    chunk_overlap: int = 150
    top_k: int = 5                 # chunks retrieved per query

    # --- Google Calendar ---
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    google_calendar_id: str = "primary"
    booking_duration_minutes: int = 30
    booking_workday_start_hour: int = 9    # local to owner_timezone
    booking_workday_end_hour: int = 18
    booking_lookahead_days: int = 14
    enable_calendar: bool = True

    # --- Abuse / safety guardrails ---
    max_input_chars: int = 2000          # reject longer single user messages
    max_messages: int = 40               # reject conversations with more turns than this
    max_total_chars: int = 20000         # reject oversized conversation payloads
    admin_token: str = ""                # required for /admin/*; blank => admin endpoints disabled
    chat_rate_per_min: int = 15          # messages/min per client
    bookings_per_day_per_client: int = 2 # rolling-24h cap per client
    bookings_per_day_total: int = 10     # rolling-24h cap across everyone
    booking_send_invites: bool = True    # False => create event but email nobody (sendUpdates=none)

    # --- API / UI ---
    backend_url: str = "http://localhost:8000"
    cors_origins: str = "*"

    @property
    def active_model(self) -> str:
        return self.gemini_model if self.llm_provider == "gemini" else self.model

    @property
    def llm_configured(self) -> bool:
        if self.llm_provider == "gemini":
            return bool(self.gemini_api_key)
        return bool(self.anthropic_api_key)

    @property
    def calendar_configured(self) -> bool:
        return bool(
            self.enable_calendar
            and self.google_client_id
            and self.google_client_secret
            and self.google_refresh_token
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
