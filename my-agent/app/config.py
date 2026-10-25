"""Mode detection and settings.

Three modes, chosen from the environment:
- fixture: LEARNING_AGENT_MODE=fixture. Scripted model, recorded sources, SQLite.
- development: WORKSHOP_DEVELOPMENT_URL is set. Development gateway, live sources, SQLite.
- hosted: WORKSHOP_BROKER_URL is set. Hosted broker, live sources, broker storage.

Fixture and development are refused when hosted variables are present, so a
local setting can never change the hosted payer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
HOSTED_VARIABLES = ("WORKSHOP_BROKER_URL", "WORKSHOP_RUN_TOKEN", "WORKSHOP_RUN_ID")


class Mode(StrEnum):
    FIXTURE = "fixture"
    DEVELOPMENT = "development"
    HOSTED = "hosted"


class ConfigError(ValueError):
    """The environment does not describe a valid run."""


@dataclass(frozen=True)
class Settings:
    mode: Mode
    port: int
    local_data_dir: Path
    openalex_mailto: str
    max_model_requests_per_visit: int
    base_url: str | None = None
    token: str | None = None
    run_id: str | None = None
    youtube_api_key: str = ""

    @property
    def scripted(self) -> bool:
        return self.mode is Mode.FIXTURE

    @property
    def videos_enabled(self) -> bool:
        """The server's own YouTube key, or the scripted fixture's recordings. A visitor can also bring a key per request."""
        return bool(self.youtube_api_key) or self.scripted

    @property
    def user_agent(self) -> str:
        contact = self.openalex_mailto or "https://github.com/lcpizani/learning-agent"
        return f"LearningAgent/0.1 (+{contact})"


def _value(env: dict[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _int(env: dict[str, str], name: str, default: int) -> int:
    raw = _value(env, name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigError(f"{name} must be a whole number.") from error
    if value <= 0:
        raise ConfigError(f"{name} must be positive.")
    return value


def load_settings(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ if env is None else env)
    requested = _value(env, "LEARNING_AGENT_MODE").lower()
    hosted = any(_value(env, name) for name in HOSTED_VARIABLES)
    development_url = _value(env, "WORKSHOP_DEVELOPMENT_URL")

    if requested and requested not in {m.value for m in Mode}:
        raise ConfigError("LEARNING_AGENT_MODE must be fixture, development or hosted.")
    if hosted and (requested in {"fixture", "development"} or development_url):
        raise ConfigError(
            "Fixture and development modes are refused inside a hosted workshop runtime."
        )

    if requested == "fixture":
        mode = Mode.FIXTURE
    elif hosted:
        mode = Mode.HOSTED
    elif development_url or requested == "development":
        mode = Mode.DEVELOPMENT
    else:
        raise ConfigError(
            "Set LEARNING_AGENT_MODE=fixture for the free scripted run, or "
            "WORKSHOP_DEVELOPMENT_URL and WORKSHOP_DEVELOPMENT_TOKEN in .env."
        )

    base_url = token = run_id = None
    if mode is Mode.DEVELOPMENT:
        base_url, token = development_url, _value(env, "WORKSHOP_DEVELOPMENT_TOKEN")
        if not base_url or not token:
            raise ConfigError(
                "Development mode needs WORKSHOP_DEVELOPMENT_URL and WORKSHOP_DEVELOPMENT_TOKEN."
            )
    elif mode is Mode.HOSTED:
        base_url = _value(env, "WORKSHOP_BROKER_URL")
        token, run_id = _value(env, "WORKSHOP_RUN_TOKEN"), _value(env, "WORKSHOP_RUN_ID")
        if not base_url or not token or not run_id:
            raise ConfigError(
                "Hosted mode needs WORKSHOP_BROKER_URL, WORKSHOP_RUN_TOKEN and WORKSHOP_RUN_ID."
            )
    if base_url and not base_url.startswith(("http://", "https://")):
        raise ConfigError("Use an HTTP or HTTPS workshop gateway.")

    data_dir = _value(env, "LOCAL_DATA_DIR")
    return Settings(
        mode=mode,
        port=_int(env, "PORT", 8080),
        local_data_dir=Path(data_dir).expanduser() if data_dir else APP_ROOT / ".local" / "data",
        openalex_mailto=_value(env, "OPENALEX_MAILTO"),
        max_model_requests_per_visit=_int(env, "MAX_MODEL_REQUESTS_PER_VISIT", 60),
        base_url=base_url.rstrip("/") if base_url else None,
        token=token or None,
        run_id=run_id or None,
        # The portal's Connections form sets APP_SECRET_YOUTUBE_API_KEY in the hosted app; .env sets YOUTUBE_API_KEY locally.
        youtube_api_key=_value(env, "APP_SECRET_YOUTUBE_API_KEY") or _value(env, "YOUTUBE_API_KEY"),
    )
