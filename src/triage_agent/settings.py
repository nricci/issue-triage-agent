"""Configuración validada del agente.

Basado en ai_agent_course/settings.py del curso. Se agregan las variables de GitHub,
persistencia y límites del agente que define `.env.example`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración validada de la aplicación. Modo fake por defecto."""

    model_config = SettingsConfigDict(
        extra="ignore",
        case_sensitive=False,
        env_file_encoding="utf-8",
        # `GEMINI_API_KEY=` (vacía, como en .env.example o docker-compose) cuenta como no
        # configurada: así USE_REAL_GEMINI=1 sin key falla al arrancar y no en la primera llamada.
        env_ignore_empty=True,
    )

    app_env: Literal["development", "testing", "production"] = "development"

    # LLM
    use_real_gemini: bool = False
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.1-flash-lite"

    # GitHub (token fine-grained, solo sobre el repo sandbox)
    use_real_github: bool = False
    github_token: SecretStr | None = None
    github_repo: str = "owner/triage-sandbox"

    # Persistencia
    database_path: Path = Path("data/triage.sqlite")
    traces_path: Path = Path("artifacts/traces.jsonl")

    # Límites del agente
    # Un run típico: get_issue, 3 lecturas en paralelo, get_issue_summary, la tool draft
    # (6-7 tool calls) y un paso extra en el que el decider devuelve "final".
    agent_max_steps: int = Field(default=10, ge=1, le=20)
    agent_max_seconds: float = Field(default=60.0, gt=0)
    agent_max_tool_calls: int = Field(default=8, ge=1, le=20)
    request_timeout_seconds: float = Field(default=20.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=8)

    # Costos (valores educativos)
    input_usd_per_million: float = Field(default=0.30, ge=0)
    output_usd_per_million: float = Field(default=2.50, ge=0)

    @model_validator(mode="after")
    def validate_live_mode(self):
        if self.use_real_gemini and self.gemini_api_key is None:
            raise ValueError("USE_REAL_GEMINI=1 requiere GEMINI_API_KEY")
        if self.use_real_github and self.github_token is None:
            raise ValueError("USE_REAL_GITHUB=1 requiere GITHUB_TOKEN")
        owner, _, name = self.github_repo.partition("/")
        if not owner or not name or "/" in name:
            raise ValueError("GITHUB_REPO debe tener el formato owner/repo")
        return self

    @classmethod
    def from_env(cls, env_path: str | Path | None = ".env"):
        """Lee variables de entorno y, si existe, el archivo `.env`.

        Las variables de entorno del proceso tienen prioridad sobre el archivo.
        """
        path = Path(env_path) if env_path is not None else None
        values = {"_env_file": path} if path is not None and path.exists() else {}
        return cls(**values)

    def api_key_value(self) -> str | None:
        return self.gemini_api_key.get_secret_value() if self.gemini_api_key else None

    def github_token_value(self) -> str | None:
        return self.github_token.get_secret_value() if self.github_token else None

    def safe_dict(self) -> dict:
        """Versión apta para logs: nunca incluye secretos."""
        data = self.model_dump(exclude={"gemini_api_key", "github_token"})
        data["gemini_api_key"] = "***configurada***" if self.gemini_api_key else None
        data["github_token"] = "***configurado***" if self.github_token else None
        return data
