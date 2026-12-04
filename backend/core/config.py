import os
from dataclasses import dataclass
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


DEFAULT_OAUTH_TOKEN_SECRET = "workspaceai-local-oauth-secret-change-in-prod"
MIN_OAUTH_TOKEN_SECRET_LENGTH = 32


_APP_ENV = os.getenv("APP_ENV", "development").strip().lower()


@dataclass
class Settings:
    # "production" enforces strict secret validation at startup.
    app_env: str = _APP_ENV
    # Unverified password accounts may only reach /auth/* until they confirm their inbox.
    # Defaults to on in production, off in development.
    require_email_verification: bool = (
        os.getenv("EMAIL_VERIFICATION_REQUIRED") or ("true" if _APP_ENV == "production" else "false")
    ).strip().lower() == "true"
    # Trust X-Forwarded-For only when running behind a known reverse proxy (nginx).
    trust_proxy: bool = os.getenv("TRUST_PROXY", "false").lower() == "true"
    rate_limit_enabled: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"
    llm_provider: str = os.getenv("LLM_PROVIDER", "mock")
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen3.5:9b")
    ollama_embed_model: str = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    ollama_tags_cache_ttl: float = float(os.getenv("OLLAMA_TAGS_CACHE_TTL", "60.0"))
    ollama_keep_alive: str = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
    ollama_num_ctx: int = int(os.getenv("OLLAMA_NUM_CTX", "3072"))
    ollama_num_predict: int = int(os.getenv("OLLAMA_NUM_PREDICT", "900"))
    ollama_include_thinking: bool = os.getenv("OLLAMA_INCLUDE_THINKING", "true").lower() == "true"
    ollama_study_timeout_seconds: float = float(os.getenv("OLLAMA_STUDY_TIMEOUT_SECONDS", "420"))

    # Redis & RQ Study Queue Configuration (empty REDIS_URL keeps synchronous mode for dev/CI)
    redis_url: str = os.getenv("REDIS_URL", "")
    rq_job_timeout_seconds: int = int(os.getenv("RQ_JOB_TIMEOUT_SECONDS", "480"))
    study_job_lease_seconds: int = int(os.getenv("STUDY_JOB_LEASE_SECONDS", "540"))
    fastembed_model: str = os.getenv("FASTEMBED_MODEL", "intfloat/multilingual-e5-small")
    embedding_backend: str = os.getenv("EMBEDDING_BACKEND", "auto")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest")
    
    # Shared Gemini free-tier budget. Google does not publish fixed free-tier numbers: read the live
    # values for your project in Google AI Studio and set them here.
    quota_enabled: bool = os.getenv("QUOTA_ENABLED", "true").lower() == "true"
    gemini_free_rpd: int = int(os.getenv("GEMINI_FREE_RPD", "250"))   # requests per day, whole project
    gemini_free_rpm: int = int(os.getenv("GEMINI_FREE_RPM", "10"))    # requests per minute, whole project
    quota_expected_users: int = max(1, int(os.getenv("QUOTA_EXPECTED_USERS", "10")))
    quota_headroom: float = min(0.9, max(0.0, float(os.getenv("QUOTA_HEADROOM", "0.2"))))
    quota_queue_wait_seconds: float = float(os.getenv("QUOTA_QUEUE_WAIT_SECONDS", "15"))
    quota_study_job_cost: int = max(1, int(os.getenv("QUOTA_STUDY_JOB_COST", "5")))

    # Retrieval relevance threshold (tau_rel)
    retrieval_min_score: float = float(os.getenv("RETRIEVAL_MIN_SCORE", "0.35"))
    tau_rel: float = float(os.getenv("TAU_REL", os.getenv("RETRIEVAL_MIN_SCORE", "0.35")))
    dense_tau_rel: float = float(os.getenv("DENSE_TAU_REL", "0.35"))
    bm25_tau_rel: float = float(os.getenv("BM25_TAU_REL", "0.35"))
    
    # Citation verification threshold (theta_match)
    citation_verify_threshold: float = float(os.getenv("CITATION_VERIFY_THRESHOLD", "0.75"))
    theta_match: float = float(os.getenv("THETA_MATCH", os.getenv("CITATION_VERIFY_THRESHOLD", "0.75")))
    
    # Gmail SMTP Real Email Configuration
    # Default to mock mode for unit tests; set to "gmail_real" only when real credentials are provided.
    email_dispatch_mode: str = os.getenv("EMAIL_DISPATCH_MODE", "mock")
    gmail_sender_email: str = os.getenv("GMAIL_SENDER_EMAIL", "")
    gmail_app_password: str = os.getenv("GMAIL_APP_PASSWORD", "")
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))

    # OAuth Social Login (Google with gmail.send, Facebook, Apple)
    oauth_frontend_url: str = os.getenv("OAUTH_FRONTEND_URL", "http://localhost:5173")
    oauth_backend_url: str = os.getenv("OAUTH_BACKEND_URL", "http://localhost:8000")
    oauth_token_secret: str = os.getenv("OAUTH_TOKEN_SECRET", DEFAULT_OAUTH_TOKEN_SECRET)
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    facebook_app_id: str = os.getenv("FACEBOOK_APP_ID", "")
    facebook_app_secret: str = os.getenv("FACEBOOK_APP_SECRET", "")
    apple_client_id: str = os.getenv("APPLE_CLIENT_ID", "")
    apple_team_id: str = os.getenv("APPLE_TEAM_ID", "")
    apple_key_id: str = os.getenv("APPLE_KEY_ID", "")
    apple_private_key: str = os.getenv("APPLE_PRIVATE_KEY", "")

    # Database Configuration (SQLite default for Local-First Zero-Config, MySQL optional)
    database_type: str = os.getenv("DATABASE_TYPE", "sqlite")
    sqlite_db_path: str = os.getenv("SQLITE_DB_PATH", "workspace_ai.db")

    # Optional MySQL Database Configuration
    mysql_host: str = os.getenv("MYSQL_HOST", "localhost")
    mysql_port: int = int(os.getenv("MYSQL_PORT", "3306"))
    mysql_user: str = os.getenv("MYSQL_USER", "root")
    mysql_password: str = os.getenv("MYSQL_PASSWORD", "")
    mysql_database: str = os.getenv("MYSQL_DATABASE", "workspace_ai")
    mysql_pool_size: int = int(os.getenv("MYSQL_POOL_SIZE", "10"))
    mysql_pool_recycle: int = int(os.getenv("MYSQL_POOL_RECYCLE", "3600"))

    @property
    def db_url(self) -> str:
        """Returns active database connection URL (SQLite or MySQL)."""
        if self.database_type.lower() == "mysql":
            pwd = f":{self.mysql_password}" if self.mysql_password else ""
            return f"mysql+pymysql://{self.mysql_user}{pwd}@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}?charset=utf8mb4"
        return f"sqlite:///{self.sqlite_db_path}"

    @property
    def mysql_url(self) -> str:
        """Backward-compatible alias for db_url."""
        return self.db_url



settings = Settings()


def validate_production_settings(current: Settings | None = None) -> None:
    """Refuse to start in production with a missing, default or weak token-encryption secret."""
    cfg = current or settings
    if cfg.app_env != "production":
        return
    secret = cfg.oauth_token_secret
    if secret == DEFAULT_OAUTH_TOKEN_SECRET or len(secret) < MIN_OAUTH_TOKEN_SECRET_LENGTH:
        raise RuntimeError(
            "OAUTH_TOKEN_SECRET must be set to a unique random value of at least "
            f"{MIN_OAUTH_TOKEN_SECRET_LENGTH} characters when APP_ENV=production "
            "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")."
        )

