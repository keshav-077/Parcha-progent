"""Runtime configuration. Secrets come from the environment only."""
from functools import lru_cache
from urllib.parse import quote

from pydantic_settings import BaseSettings, SettingsConfigDict

SAMPLE_RATE = 16_000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_secret: str = ""
    database_url: str = "sqlite:///./parcha.db"
    # On AWS the password comes from a secret store on its own, so the address is put together here.
    db_host: str = ""
    db_name: str = "parcha"
    db_user: str = "parcha"
    db_password: str = ""
    audio_retention_hours: int = 24

    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    sarvam_api_key: str = ""  # the voice assistant uses Sarvam first when this is set
    sarvam_brain: str = "sarvam-105b-conversations"
    # "Continue with Google" is shown only when both are set.
    google_client_id: str = ""
    google_client_secret: str = ""

    # provider:model, tried in order. The second look uses a different maker's model on purpose.
    extract_route: str = (
        "gemini:gemini-3.5-flash-lite,gemini:gemini-3.1-flash-lite,groq:qwen/qwen3.8-27b,"
        "groq:openai/gpt-oss-120b,gemini:gemini-3-flash-preview,gemini:gemini-3.6-flash"
    )
    audit_route: str = (
        "groq:qwen/qwen3.8-27b,groq:openai/gpt-oss-120b,gemini:gemini-3.1-flash-lite,gemini:gemini-3-flash-preview,gemini:gemini-3.5-flash-lite"
    )
    # Is somebody asking for privacy? Not the model that writes first, so the two do not use up one allowance.
    guard_route: str = "gemini:gemini-3.1-flash-lite,gemini:gemma-4-26b-a4b-it,groq:openai/gpt-oss-20b,gemini:gemini-3.5-flash-lite"
    llm_daily_call_budget: int = 5000
    llm_timeout_s: float = 30.0

    live_model: str = "gemini-transcribe-live-1"
    assistant_models: str = "gemini-3.8-live,gemini-4-live,gemini-2.5-flash-native-audio-latest"  # speaks and acts: "Hey Scribe"
    # Voice connections one copy of the app may hold open before they are needed. They save about a second on very short
    # requests, but each counts against Google's limit on open sessions. A free key reaches it with a few doctors, so keep this at 1.
    spare_connections: int = 1
    listen_models: str = "gemini-3.1-flash-lite,gemini-3.5-flash-lite"  # hear a few unclear seconds; the first hears Telugu better
    transcribe_models: str = "gemini-transcribe-1,gemini-3.5-transcribe"
    whisper_model: str = "whisper-large-v3"  # Groq, last resort: no speaker separation

    max_visit_seconds: int = 30 * 60
    max_upload_bytes: int = 40 * 1024 * 1024
    max_text_chars: int = 30_000
    grant_ttl_seconds: int = 45 * 60
    max_visits_per_day: int = 200

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def validate_for_startup(self) -> None:
        if self.is_production and len(self.app_secret) < 32:
            raise RuntimeError("APP_SECRET must be at least 32 characters in production")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.db_host:
        s.database_url = f"postgresql://{quote(s.db_user, safe='')}:{quote(s.db_password, safe='')}@{s.db_host}/{s.db_name}?sslmode=require"
    if not s.app_secret and not s.is_production:
        s.app_secret = "development-only-secret-do-not-deploy-000000"
    return s
