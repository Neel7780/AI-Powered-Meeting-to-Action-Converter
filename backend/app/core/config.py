import os
from pathlib import Path

from dotenv import load_dotenv

_backend_env = Path(__file__).resolve().parent.parent.parent / ".env"
if _backend_env.exists():
    load_dotenv(_backend_env)
load_dotenv()

class Settings:
    PROJECT_NAME: str = "ActionPulse Backend"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "production").strip().lower() or "production"

    # Supabase Configuration
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    # Amazon Bedrock (server-only bearer API key)
    AWS_BEARER_TOKEN_BEDROCK: str = os.getenv("AWS_BEARER_TOKEN_BEDROCK", "")
    AWS_REGION: str = os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
    BEDROCK_MODEL_ID: str = os.getenv("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    LLM_PROVIDER_ALLOWLIST: list[str] = [
        p.strip() for p in os.getenv("LLM_PROVIDER_ALLOWLIST", "bedrock,gemini").split(",") if p.strip()
    ]
    AI_NOTICE_VERSION: str = os.getenv("AI_NOTICE_VERSION", "2026-09-v1")
    CHAT_USER_DAILY_LIMIT: int = int(os.getenv("CHAT_USER_DAILY_LIMIT", "20"))
    CHAT_GLOBAL_DAILY_LIMIT: int = int(os.getenv("CHAT_GLOBAL_DAILY_LIMIT", "300"))
    CHAT_USER_MINUTE_LIMIT: int = int(os.getenv("CHAT_USER_MINUTE_LIMIT", "5"))
    STORAGE_BUCKET_TRANSCRIPTS: str = "meeting-transcripts"

    # Speaker diarization worker for offline (in-app recorded) meetings.
    # Self-hosted on a free Hugging Face Space, see diarization-worker/README.md.
    DIARIZATION_WORKER_URL: str = os.getenv("DIARIZATION_WORKER_URL", "").rstrip("/")
    DIARIZATION_WORKER_SECRET: str = os.getenv("DIARIZATION_WORKER_SECRET", "")
    DIARIZATION_TIMEOUT_SECONDS: float = float(os.getenv("DIARIZATION_TIMEOUT_SECONDS", "3600"))

    # Google Calendar Integration (OAuth 2.0)
    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI: str = os.getenv("GOOGLE_REDIRECT_URI", "")
    CALENDAR_ENCRYPTION_SECRET: str = os.getenv("CALENDAR_ENCRYPTION_SECRET", "")
    CALENDAR_TOKEN_ENCRYPTION_KEY: str = os.getenv("CALENDAR_TOKEN_ENCRYPTION_KEY", "")
    CALENDAR_OAUTH_STATE_SECRET: str = os.getenv("CALENDAR_OAUTH_STATE_SECRET", "")

    # GitHub App integration: server-only credentials, separate from sign-in.
    GITHUB_APP_ID: str = os.getenv("GITHUB_APP_ID", "")
    GITHUB_APP_SLUG: str = os.getenv("GITHUB_APP_SLUG", "")
    GITHUB_CLIENT_ID: str = os.getenv("GITHUB_CLIENT_ID", "")
    GITHUB_CLIENT_SECRET: str = os.getenv("GITHUB_CLIENT_SECRET", "")
    GITHUB_PRIVATE_KEY: str = os.getenv("GITHUB_PRIVATE_KEY", "").replace("\\n", "\n")
    GITHUB_WEBHOOK_SECRET: str = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    GITHUB_REDIRECT_URI: str = os.getenv("GITHUB_REDIRECT_URI", "")

    # Slack App Integration (multi-tenant workspace OAuth + Events/Commands/Interactions)
    SLACK_CLIENT_ID: str = os.getenv("SLACK_CLIENT_ID", "")
    SLACK_CLIENT_SECRET: str = os.getenv("SLACK_CLIENT_SECRET", "")
    SLACK_SIGNING_SECRET: str = os.getenv("SLACK_SIGNING_SECRET", "")
    SLACK_REDIRECT_URI: str = os.getenv(
        "SLACK_REDIRECT_URI",
        "https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/oauth/callback",
    )
    SLACK_BOT_SCOPES: str = os.getenv(
        "SLACK_BOT_SCOPES",
        "chat:write,channels:read,groups:read,users:read,users:read.email,im:write,commands,app_mentions:read",
    )
    SLACK_TOKEN_ENCRYPTION_KEY: str = os.getenv("SLACK_TOKEN_ENCRYPTION_KEY", "")
    SLACK_INTEGRATION_ENABLED: bool = (
        os.getenv("SLACK_INTEGRATION_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
    )

    # SMTP Configuration (Free tier: Gmail App Password or Brevo)
    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "")
    SMTP_PASS: str = os.getenv("SMTP_PASS", os.getenv("SMTP_PASSWORD", ""))
    MAIL_FROM: str = os.getenv("MAIL_FROM", os.getenv("EMAIL_FROM", "ActionPulse <noreply@actionpulse.app>"))
    # Brevo HTTPS API key (xkeysib-...). When set it is used instead of SMTP,
    # which Render's free tier blocks.
    BREVO_API_KEY: str = os.getenv("BREVO_API_KEY", "")
    # Backwards compatibility aliases
    SMTP_PASSWORD: str = SMTP_PASS
    EMAIL_FROM: str = MAIL_FROM

    # Application Frontend URL (for email links and redirects)
    # Supports FRONTEND_URL (e.g. Vercel deployment), falling back to APP_URL or localhost
    APP_URL: str = os.getenv("FRONTEND_URL", os.getenv("APP_URL", "http://localhost:5173"))

    # Internal tick keep-alive secret
    INTERNAL_TICK_SECRET: str = os.getenv("INTERNAL_TICK_SECRET", "")

    # CORS: CORS_ORIGINS (comma-separated) replaces the local dev defaults; the deployed
    # frontend is always allowed so an env override can't lock it out. Origins never end
    # in "/", so a trailing slash in an env value would silently never match.
    CORS_ORIGINS: list[str] = [
        origin.strip().rstrip("/")
        for origin in [
            *os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000").split(","),
            "https://ai-powered-meeting-to-action-conver.vercel.app",
            os.getenv("FRONTEND_URL", ""),
        ]
        if origin.strip()
    ]

settings = Settings()
