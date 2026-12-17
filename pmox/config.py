"""Configuration loading for pmox.

Settings are merged from (lowest to highest priority):
    defaults  <  TOML config file  <  environment variables  <  explicit CLI overrides
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - we require >=3.11
    tomllib = None  # type: ignore[assignment]

DEFAULT_PORT = 8006
DEFAULT_TIMEOUT = 30

ENV_CONTEXT = "PMOX_CONTEXT"
ENV_HOST = "PROXMOX_HOST"
ENV_PORT = "PROXMOX_PORT"
ENV_TOKEN_ID = "PROXMOX_TOKEN_ID"
ENV_TOKEN_SECRET = "PROXMOX_TOKEN_SECRET"
ENV_VERIFY_SSL = "PROXMOX_VERIFY_SSL"
ENV_TIMEOUT = "PROXMOX_TIMEOUT"
ENV_NET_CIDR = "PROXMOX_NET_CIDR"
ENV_NET_GATEWAY = "PROXMOX_NET_GATEWAY"
ENV_NET_POOL = "PROXMOX_NET_POOL"
ENV_NET_NAMESERVER = "PROXMOX_NET_NAMESERVER"
ENV_DEFAULT_IMPORT_STORAGE = "PROXMOX_DEFAULT_IMPORT_STORAGE"
ENV_DEFAULT_SSH_KEY = "PROXMOX_DEFAULT_SSH_KEY"
ENV_DEFAULT_CIUSER = "PROXMOX_DEFAULT_CIUSER"
ENV_AGENT_TEMPLATES = "PMOX_AGENT_TEMPLATES"


class ConfigError(Exception):
    """Raised when configuration is invalid or incomplete."""


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _parse_verify_ssl(value: bool | str) -> bool | str:
    if _parse_bool(value):
        return True
    if str(value).strip().lower() in {"0", "false", "no", "off"}:
        return False

    path = Path(value)
    if not path.is_file():
        raise ConfigError(f"verify_ssl CA bundle is not a file or does not exist: {path}")
    return str(path)


@dataclass
class Settings:
    host: Optional[str] = None
    port: int = DEFAULT_PORT
    token_id: Optional[str] = None  # full form: user@realm!tokenname
    token_secret: Optional[str] = None
    verify_ssl: bool | str = False  # default OFF: homelab Proxmox uses self-signed certs
    timeout: int = DEFAULT_TIMEOUT
    net_cidr: Optional[str] = None
    net_gateway: Optional[str] = None
    net_pool: Optional[str] = None
    net_nameserver: Optional[str] = None
    default_import_storage: Optional[str] = None
    default_ssh_key: Optional[str] = None
    default_ciuser: Optional[str] = None
    # vm up clones a matching agent template automatically (built via `template build`)
    agent_templates: bool = True
    context: Optional[str] = None

    @property
    def user(self) -> Optional[str]:
        """The ``user@realm`` portion of the token id."""
        if not self.token_id:
            return None
        return self.token_id.split("!", 1)[0]

    @property
    def token_name(self) -> Optional[str]:
        """The token-name portion of the token id (after ``!``)."""
        if not self.token_id or "!" not in self.token_id:
            return None
        return self.token_id.split("!", 1)[1]

    def validate(self) -> "Settings":
        """Ensure the settings are complete enough to connect. Raises ConfigError otherwise."""
        missing = []
        if not self.host:
            missing.append(ENV_HOST)
        if not self.token_id:
            missing.append(ENV_TOKEN_ID)
        if not self.token_secret:
            missing.append(_context_key(ENV_TOKEN_SECRET, self.context) if self.context else ENV_TOKEN_SECRET)
        if missing:
            raise ConfigError(
                "Missing required configuration: "
                + ", ".join(missing)
                + ". Provide them via environment variables, a TOML config file, or CLI flags. "
                + "See https://lukebward.github.io/pmox/configuration/"
            )
        if "!" not in (self.token_id or ""):
            raise ConfigError(
                f"token_id must look like 'user@realm!tokenname' (got {self.token_id!r})."
            )
        return self


def default_config_path() -> Path:
    override = os.environ.get("PMOX_CONFIG")
    if override:
        return Path(override)
    return Path.home() / ".config" / "pmox" / "config.toml"


def _load_config_file(path: Path) -> dict:
    if not path.exists():
        return {}
    if tomllib is None:  # pragma: no cover
        raise ConfigError("tomllib is unavailable on this Python; cannot read a config file.")
    with path.open("rb") as handle:
        try:
            data = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
    return data


def _coerce(source: dict, *, keys: dict) -> dict:
    """Pull recognised keys out of ``source`` applying the given coercion callables."""
    out: dict = {}
    for dest, (src_key, coerce) in keys.items():
        if src_key in source and source[src_key] not in (None, ""):
            try:
                out[dest] = coerce(source[src_key])
            except (TypeError, ValueError) as exc:
                kind = "a number" if coerce is int else "a valid value"
                raise ConfigError(
                    f"{src_key} must be {kind} (got {source[src_key]!r})."
                ) from exc
    return out


def _from_file(data: dict) -> dict:
    conn = data["proxmox"] if isinstance(data.get("proxmox"), dict) else data
    out = _coerce(
        conn,
        keys={
            "host": ("host", str),
            "port": ("port", int),
            "token_id": ("token_id", str),
            "token_secret": ("token_secret", str),
            "verify_ssl": ("verify_ssl", str),
            "timeout": ("timeout", int),
        },
    )
    out.update(_coerce(
        data.get("network") or {},
        keys={
            "net_cidr": ("cidr", str),
            "net_gateway": ("gateway", str),
            "net_pool": ("pool", str),
            "net_nameserver": ("nameserver", str),
        },
    ))
    defaults = data.get("defaults") or {}
    out.update(_coerce(
        defaults,
        keys={
            "default_import_storage": ("import_storage", str),
            "default_ssh_key": ("ssh_key", str),
            "default_ciuser": ("ciuser", str),
        },
    ))
    # bool: an explicit false must be honoured (same treatment as verify_ssl)
    if "agent_templates" in defaults and defaults["agent_templates"] != "":
        out["agent_templates"] = _parse_bool(defaults["agent_templates"])
    return out


def _from_env(env: dict) -> dict:
    out = _coerce(
        env,
        keys={
            "host": (ENV_HOST, str),
            "port": (ENV_PORT, int),
            "verify_ssl": (ENV_VERIFY_SSL, str),
            "token_id": (ENV_TOKEN_ID, str),
            "token_secret": (ENV_TOKEN_SECRET, str),
            "timeout": (ENV_TIMEOUT, int),
            "net_cidr": (ENV_NET_CIDR, str),
            "net_gateway": (ENV_NET_GATEWAY, str),
            "net_pool": (ENV_NET_POOL, str),
            "net_nameserver": (ENV_NET_NAMESERVER, str),
            "default_import_storage": (ENV_DEFAULT_IMPORT_STORAGE, str),
            "default_ssh_key": (ENV_DEFAULT_SSH_KEY, str),
            "default_ciuser": (ENV_DEFAULT_CIUSER, str),
        },
    )
    if ENV_AGENT_TEMPLATES in env and env[ENV_AGENT_TEMPLATES] != "":
        out["agent_templates"] = _parse_bool(env[ENV_AGENT_TEMPLATES])
    return out


def _context_key(key: str, name: str) -> str:
    return f"{key}_{name.upper().replace('-', '_')}"


def _select_context(data: dict, env: dict, name: str) -> dict:
    contexts = data.get("contexts")
    if not isinstance(contexts, dict) or name not in contexts:
        raise ConfigError(f"Unknown context {name!r}. Define [contexts.{name}] in your config file.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not isinstance(contexts[name], dict):
        raise ConfigError("Expected a context table named with letters, digits, underscores or hyphens.")
    secret_key = _context_key(ENV_TOKEN_SECRET, name)
    if any(other != name and _context_key(ENV_TOKEN_SECRET, other) == secret_key for other in contexts):
        raise ConfigError(f"Multiple contexts map to {secret_key}. Rename one to avoid sharing credentials.")

    # Never combine a selected host with another connection's credentials or TLS settings.
    for key in (ENV_HOST, ENV_PORT, ENV_TOKEN_ID, ENV_TOKEN_SECRET, ENV_VERIFY_SSL, ENV_TIMEOUT):
        env[key] = env.get(_context_key(key, name))
    return {**data, "proxmox": contexts[name]}


def load_settings(
    env: Optional[dict] = None,
    config_path: Optional[Path] = None,
    overrides: Optional[dict] = None,
    context: Optional[str] = None,
) -> Settings:
    """Build :class:`Settings` by merging config file, environment, and overrides.

    Does NOT validate; call :meth:`Settings.validate` before connecting.
    """
    env = dict(os.environ if env is None else env)
    explicit = config_path is not None or bool(os.environ.get("PMOX_CONFIG"))
    if config_path is None:
        config_path = default_config_path()
    if explicit and not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")

    data = _load_config_file(config_path)
    if context is None:
        context = env.get(ENV_CONTEXT) or None
    if context is not None:
        data = _select_context(data, env, context)

    merged = _from_file(data)
    merged.update(_from_env(env))
    if overrides:
        merged.update({k: v for k, v in overrides.items() if v is not None})

    # Only check the CA file selected after applying environment and CLI overrides.
    if "verify_ssl" in merged:
        merged["verify_ssl"] = _parse_verify_ssl(merged["verify_ssl"])
    return Settings(context=context, **merged)
