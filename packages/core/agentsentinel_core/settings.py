"""Runtime configuration. All values come from environment variables prefixed AS_ (see .env.example)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AS_", env_file=".env", extra="ignore")

    env: str = "development"
    database_url: str = "postgresql+psycopg://agentsentinel:agentsentinel_dev_only@127.0.0.1:55432/agentsentinel"
    db_pool_size: int = 20
    db_max_overflow: int = 20
    opa_url: str = "http://127.0.0.1:8181"
    opa_timeout_s: float = 2.0
    providers_url: str = "http://127.0.0.1:8090"
    provider_timeout_s: float = 2.0
    # Provider idempotency-key retention (Stripe v1: >= 24h). We only re-send inside this window minus margin.
    provider_idempotency_window_s: int = 23 * 3600

    # Secrets (dev defaults are INSECURE and refused when env=production)
    secret_key: str = "dev-insecure-secret-change-me"
    gateway_hmac_key: str = "dev-insecure-gateway-hmac-change-me"
    webhook_secret: str = "dev-insecure-webhook-secret"
    agent_secret_pepper: str = "dev-insecure-pepper"
    jwt_private_key_path: str = ".secrets/agent_jwt_ed25519.pem"
    agent_token_ttl_s: int = 900
    session_ttl_s: int = 8 * 3600
    cookie_secure: bool = False

    # Worker
    worker_lease_s: int = 15
    worker_poll_s: float = 0.05
    reconcile_after_s: float = 0.0
    max_step_attempts: int = 6

    # AI (optional; deterministic offline provider is default)
    llm_provider: str = "offline"  # offline | anthropic | openai | openai_compatible
    llm_model: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""

    # Fault injection (tests/demo only; refused in production)
    fault_crash_after_provider_call: bool = False

    def assert_safe_for_production(self) -> None:
        if self.env == "production":
            for name in ("secret_key", "gateway_hmac_key", "webhook_secret", "agent_secret_pepper"):
                if getattr(self, name).startswith("dev-insecure"):
                    raise RuntimeError(f"AS_{name.upper()} must be set in production")
            if self.fault_crash_after_provider_call:
                raise RuntimeError("fault injection must be disabled in production")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.assert_safe_for_production()
    return s
