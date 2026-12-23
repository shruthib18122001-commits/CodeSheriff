from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Database
    database_url: str = "postgresql://postgres:postgres@localhost:5432/codesheriff"
    redis_url: str = "redis://localhost:6379/0"

    # MongoDB holds the AI call log (app/services/ai_log.py). Empty turns
    # logging off; the app works the same without it.
    mongodb_url: str = ""
    mongodb_db: str = "codesheriff"
    # Log entries delete themselves after this many days (TTL index).
    ai_log_retention_days: int = 30

    # Comma-separated emails that may open the AI health page.
    admin_emails: str = ""

    # Google OAuth (the only sign-in method). Create a "Web application"
    # OAuth client in Google Cloud Console and register this redirect URI.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"

    # JWT
    jwt_secret: str = "change-this-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24  # 1 day

    # LLM provider: NVIDIA API Catalog (build.nvidia.com), which exposes an
    # OpenAI-compatible API. Generation + embeddings both go through it.
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    # The catalog retires models over time (calls then fail with HTTP 410):
    # list what's currently live with GET {nvidia_base_url}/models.
    nvidia_chat_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    # Optional: a bigger model used only for "high" effort questions, e.g.
    # nvidia/nemotron-3-ultra-550b-a55b. Empty = nvidia_chat_model for all.
    nvidia_reasoning_model: str = ""
    # Used only when a question has image attachments.
    nvidia_vision_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    # Must support the `dimensions` parameter so vectors fit the 768-dim
    # pgvector column (see app/models/code_chunk.py::EMBEDDING_DIM).
    nvidia_embedding_model: str = "nvidia/nemotron-3.5-embed-1b"
    # "low" | "medium" | "high" -- used when a request doesn't pick an effort.
    default_effort: str = "low"

    # Stripe
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_pro: str = ""
    stripe_price_team: str = ""
    frontend_base_url: str = "http://localhost:5173"

    class Config:
        env_file = ".env"
        # Tolerate leftover keys from older setups (e.g. GEMINI_API_KEY)
        # instead of refusing to start.
        extra = "ignore"


settings = Settings()
