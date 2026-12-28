"""Settings from environment variables and an optional `.env`. Secret values are never logged."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent

# The published password of the demo panel, not a secret. While it is in use, the panel hides addresses.
DEMO_PASSWORD = "111"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore")

    llm_provider: Literal["gemini", "none"] = "gemini"
    llm_api_key: SecretStr | None = None
    llm_model: str = "gemini-3.5-flash-lite"
    # The free limit is counted per model, so the second one answers when the first is used up.
    llm_spare_model: str | None = "gemini-3.1-flash-lite"
    llm_timeout_s: float = Field(default=6.0, gt=0)

    whatsapp_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_api_version: str = "v27.0"

    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_from: str = "whatsapp:+14155238886"  # the shared Sandbox number
    # The address Twilio calls; Render sets RENDER_EXTERNAL_URL by itself.
    public_url: str | None = Field(default=None, validation_alias=AliasChoices("public_url", "render_external_url"))

    d360_api_key: SecretStr | None = None  # 360dialog Sandbox: comes in WhatsApp after START

    dashboard_password: SecretStr | None = None
    dashboard_jury_password: SecretStr | None = None  # read only, test orders only, no personal details
    panel_password: SecretStr = SecretStr(DEMO_PASSWORD)
    commit: str | None = Field(default=None, validation_alias=AliasChoices("render_git_commit", "git_commit"))
    database_url: str = f"sqlite:///{(ROOT / 'data' / 'local' / 'bot.db').as_posix()}"
    log_level: str = "INFO"

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider != "none" and self.llm_api_key is not None

    @property
    def whatsapp_enabled(self) -> bool:
        return all((self.whatsapp_token, self.whatsapp_phone_number_id, self.whatsapp_app_secret))

    @property
    def d360_enabled(self) -> bool:
        return self.d360_api_key is not None

    @property
    def twilio_missing(self) -> list[str]:
        """Names of the empty variables, never their values."""
        values = {
            "TWILIO_ACCOUNT_SID": self.twilio_account_sid,
            "TWILIO_AUTH_TOKEN": self.twilio_auth_token,
            "PUBLIC_URL": self.public_url,
        }
        return [name for name, value in values.items() if not value]

    @property
    def twilio_enabled(self) -> bool:
        return not self.twilio_missing


@lru_cache
def get_settings() -> Settings:
    return Settings()
