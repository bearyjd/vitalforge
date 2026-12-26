"""Connector settings, read once at startup. Anything missing or malformed stops the service.

Error messages name the variable, never its value: hostnames, the email and the
profile slug are personal, and startup errors end up in logs.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.1.0"

_HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
_TEAM_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_AUD_RE = re.compile(r"^[a-f0-9]{64}$")
_EMAIL_RE = re.compile(r"^[^@\s,;*]+@[^@\s,;*]+\.[^@\s,;*]+$")
# Same rule as shared/slugs.py. Copied, not imported: this service must not
# carry the shared package, which holds the database and Garmin layers.
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
_UPSTREAM_RE = re.compile(r"^http://[a-z0-9][a-z0-9.-]*(:[0-9]{1,5})?$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,256}$")


class ConfigError(RuntimeError):
    """A setting is missing or malformed. The message never contains the value."""


@dataclass(frozen=True)
class Settings:
    mode: str
    host: str
    team: str
    audience: str
    email: str = field(repr=False)
    slug: str = field(default="", repr=False)
    token: str = field(default="", repr=False)
    dashboard_url: str = "http://vitalforge-dashboard:8086"
    weight_url: str = "http://vitalforge-weight:8085"
    calls_per_minute: int = 20
    calls_per_day: int = 300

    @property
    def issuer(self) -> str:
        return f"https://{self.team}.cloudflareaccess.com"


def _required(env: Mapping[str, str], name: str, pattern: re.Pattern[str]) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set")
    if name in {"CONNECTOR_HOST", "CONNECTOR_ACCESS_TEAM", "CONNECTOR_ALLOWED_EMAIL"}:
        value = value.lower()
    if not pattern.fullmatch(value):
        raise ConfigError(f"{name} is not in the expected format")
    return value


def _limit(env: Mapping[str, str], name: str, default: int, maximum: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw[:9]) <= maximum:
        raise ConfigError(f"{name} must be a whole number from 1 to {maximum}")
    return int(raw)


def _upstream(env: Mapping[str, str], name: str, default: str) -> str:
    value = env.get(name, "").strip() or default
    if not _UPSTREAM_RE.fullmatch(value):
        raise ConfigError(f"{name} must be a plain http://host:port address on the private network")
    return value


def _read_token(env: Mapping[str, str]) -> str:
    path = env.get("CONNECTOR_TOKEN_FILE", "").strip()
    if not path:
        raise ConfigError("CONNECTOR_TOKEN_FILE is not set")
    try:
        token = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        raise ConfigError("CONNECTOR_TOKEN_FILE cannot be read") from None
    if not _TOKEN_RE.fullmatch(token):
        raise ConfigError("CONNECTOR_TOKEN_FILE does not hold a VitalForge token")
    return token


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    mode = env.get("CONNECTOR_MODE", "").strip().lower() or "test"
    if mode not in {"test", "live"}:
        raise ConfigError("CONNECTOR_MODE must be test or live")
    live = mode == "live"
    return Settings(
        mode=mode,
        host=_required(env, "CONNECTOR_HOST", _HOST_RE),
        team=_required(env, "CONNECTOR_ACCESS_TEAM", _TEAM_RE),
        audience=_required(env, "CONNECTOR_ACCESS_AUD", _AUD_RE),
        email=_required(env, "CONNECTOR_ALLOWED_EMAIL", _EMAIL_RE),
        # Test mode never reads the profile or the token, so it cannot use them.
        slug=_required(env, "CONNECTOR_PROFILE_SLUG", _SLUG_RE) if live else "",
        token=_read_token(env) if live else "",
        dashboard_url=_upstream(env, "CONNECTOR_DASHBOARD_URL", Settings.dashboard_url),
        weight_url=_upstream(env, "CONNECTOR_WEIGHT_URL", Settings.weight_url),
        calls_per_minute=_limit(env, "CONNECTOR_CALLS_PER_MINUTE", Settings.calls_per_minute, 120),
        calls_per_day=_limit(env, "CONNECTOR_CALLS_PER_DAY", Settings.calls_per_day, 5000),
    )
