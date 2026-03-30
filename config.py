"""
config.py — Centralised settings via pydantic-settings.
All values are loaded from environment variables or a .env file.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # ── Google Gemini (primary LLM) ──────────────────────────────────────────
    google_api_key: str = Field("", description="Google Gemini API key")
    gemini_model: str = Field("gemini-2.0-flash", description="Gemini model ID")

    # ── Anthropic (legacy/fallback) ──────────────────────────────────────────
    anthropic_api_key: str = Field("", description="Anthropic API key (optional)")
    claude_model: str = Field("claude-sonnet-4-5", description="Claude model ID")

    # ── Slack ────────────────────────────────────────────────────────────────
    slack_bot_token: str = Field(..., description="xoxb-... Slack bot token")
    slack_channel_id: str = Field(..., description="Target Slack channel ID")

    # ── Kubernetes / MCP ────────────────────────────────────────────────────
    kubeconfig_path: str = Field("~/.kube/config", description="Path to kubeconfig")
    kubectl_timeout: int = Field(30, description="kubectl command timeout in seconds")
    max_remediation_retries: int = Field(3, description="Max auto-remediation attempts")

    # ── Agent behaviour ──────────────────────────────────────────────────────
    dry_run: bool = Field(False, description="If True, plan but never execute kubectl")
    auto_approve_severity: list[str] = Field(
        default=["low", "medium"],
        description="Severity levels that skip human approval",
    )
    require_human_approval_for: list[str] = Field(
        default=["high", "critical"],
        description="Severity levels requiring Slack approval before execution",
    )

    # ── FastAPI ──────────────────────────────────────────────────────────────
    webhook_secret: str = Field("changeme", description="HMAC secret for webhook auth")
    host: str = "0.0.0.0"
    port: int = 8080


settings = Settings()
