"""Application settings, loaded from environment variables or a .env file.

App settings use the SANTA_ prefix. A few platform variables are also read without
the prefix so a Vercel + Neon project works with no renaming:
  DATABASE_URL / POSTGRES_URL   (added by the Neon integration)
  BREVO_API_KEY                 (email provider key)
  VERCEL_PROJECT_PRODUCTION_URL (Vercel system variable, used for the share link)
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"), env_prefix="SANTA_", extra="ignore", populate_by_name=True
    )

    app_name: str = "Pravaig Secret Santa"
    public_url: str = Field(
        default="",
        validation_alias=AliasChoices("SANTA_PUBLIC_URL", "VERCEL_PROJECT_PRODUCTION_URL"),
        description="Link shown to the organiser for sharing.",
    )
    secret_key: str = Field(
        default="",
        description="Signs sessions and hashes login codes. If unset with Postgres, derived from DATABASE_URL.",
    )
    database_url: str = Field(
        default="sqlite:///./data/santa.db",
        validation_alias=AliasChoices("SANTA_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL"),
    )

    allowed_email_domain: str = "pravaig.com"
    admin_emails: str = Field(
        default="giritharan.m@pravaig.com,sirisha.mv@pravaig.com,kavya.narayanan@pravaig.com",
        description="Comma-separated organiser emails. Only these people see or can use the organiser controls.",
    )

    otp_ttl_minutes: int = Field(default=10, ge=1, le=60)
    otp_max_attempts: int = Field(default=5, ge=1, le=20)
    otp_resend_seconds: int = Field(default=60, ge=0)
    otp_hourly_limit: int = Field(default=5, ge=1)

    session_https_only: bool = Field(default_factory=lambda: bool(os.environ.get("VERCEL")))
    # Long-lived: the cookie also holds the device lock, so it must outlast the event.
    session_max_age_hours: int = Field(default=24 * 60, ge=1)

    email_backend: Literal["console", "smtp", "brevo"] | None = None  # None: brevo if a key is set, else console
    email_from_address: str = "giritharan.m@pravaig.com"
    email_from_name: str = "Pravaig Secret Santa"
    brevo_api_key: str = Field(default="", validation_alias=AliasChoices("SANTA_BREVO_API_KEY", "BREVO_API_KEY"))
    email_timeout_seconds: int = 15

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_ssl: bool = False  # True for port 465, False for STARTTLS on 587
    smtp_timeout_seconds: int = 15

    log_level: str = "INFO"

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, value: str) -> str:
        value = value.strip()
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @model_validator(mode="after")
    def _fill_defaults(self) -> Settings:
        if self.email_backend is None:
            self.email_backend = "brevo" if self.brevo_api_key else "console"
        if not self.secret_key and not self.is_sqlite:
            # The database URL already contains a password nobody else has, so a key
            # derived from it is just as private. Changing the URL signs everyone out.
            self.secret_key = hashlib.sha256(f"secret-santa-session:{self.database_url}".encode()).hexdigest()
        if not self.secret_key and self.is_sqlite and os.environ.get("VERCEL"):
            raise ValueError(
                "DATABASE_URL is not set. In Vercel open Storage, create a Neon Postgres database "
                "and connect it to this project"
            )
        if len(self.secret_key) < 32:
            raise ValueError("SANTA_SECRET_KEY must be set to at least 32 characters")
        return self

    @field_validator("public_url")
    @classmethod
    def _normalise_public_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            value = "https://" + value
        return value

    @property
    def admin_email_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.admin_emails.split(",") if e.strip())

    @property
    def domain_suffix(self) -> str:
        return "@" + self.allowed_email_domain.lower().lstrip("@")

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
