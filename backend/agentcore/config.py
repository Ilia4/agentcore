from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, PrivateAttr, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from agentcore.evaluation.adapters import EvaluationAdapter
    from agentcore.testing.sandbox import SandboxBackend

CONNECTOR_FILENAME = "agentcore-connector-0.3.0.zip"
BRIDGE_FILENAME = "agentcore-bridge-0.3.0.zip"


class Settings(BaseSettings):
    # Only trusted application composition can install the Supervisor adapter.
    # Environment variables and API payloads cannot select a transport.
    _sandbox_backend: "SandboxBackend | None" = PrivateAttr(default=None)
    _evaluation_adapter: "EvaluationAdapter | None" = PrivateAttr(default=None)
    model_config = SettingsConfigDict(
        env_prefix="AGENTCORE_", env_ignore_empty=True, hide_input_in_errors=True
    )

    environment: Literal["development", "test", "production"] = "development"
    release: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    deployed_at: datetime | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: SecretStr | None = None
    session_lifetime_seconds: int = Field(default=28800, ge=300, le=86400)
    registration_mode: Literal["closed", "approval_required", "invite_only"] = "closed"
    telegram_enabled: bool = False
    telegram_bot_token: SecretStr | None = None
    telegram_admin_user_id: int | None = Field(default=None, gt=0)
    telegram_admin_chat_id: int | None = Field(default=None, gt=0)
    telegram_site_origin: str = ""
    artifacts_dir: Path = Path("artifacts")
    artifact_max_bytes: int = Field(default=8 * 1024 * 1024, ge=1, le=64 * 1024 * 1024)
    artifact_retention_hours: int = Field(default=336, ge=1, le=8760)
    script_retention_hours: int = Field(default=336, ge=1, le=8760)
    artifact_cleanup_grace_hours: int = Field(default=24, ge=1, le=720)
    registry_fixture_mode: bool = False
    execution_mode: Literal["disabled", "trusted_fixture", "isolated"] = "disabled"
    execution_payload_hours: int = Field(default=24, ge=1, le=168)
    execution_parallel: int = Field(default=2, ge=1, le=8)
    execution_agent_queue: int = Field(default=8, ge=1, le=100)
    execution_project_queue: int = Field(default=24, ge=1, le=200)
    connector_archive: Path = Path("dist") / CONNECTOR_FILENAME
    connector_machine_origin: str | None = None
    connector_ca_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    pattern_threshold: float = Field(default=0.80, ge=0.5, le=1)
    pattern_min_tasks: int = Field(default=3, ge=2, le=100)
    ai_synthetic_mode: bool = False
    ai_bridge_archive: Path = Path("dist") / BRIDGE_FILENAME

    @property
    def sandbox_backend(self) -> "SandboxBackend | None":
        return self._sandbox_backend if self.execution_mode == "isolated" else None

    @property
    def evaluation_adapter(self) -> "EvaluationAdapter | None":
        if self.environment in {"development", "test"} and self.ai_synthetic_mode:
            return self._evaluation_adapter
        return None
