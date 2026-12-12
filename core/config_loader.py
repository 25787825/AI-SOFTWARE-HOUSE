"""Configuration and environment loader for AI Software House."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List


REPO_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv_file(env_path: Path | str | None = None) -> Dict[str, str]:
    """Parse a .env file without overwriting existing process environment variables."""
    path = Path(env_path) if env_path else REPO_ROOT / ".env"
    loaded: Dict[str, str] = {}
    if not path.is_file():
        return loaded
    with path.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                loaded[key] = val
                if key not in os.environ:
                    os.environ[key] = val
    return loaded


def parse_bool_env(name: str, default: bool | None = None) -> bool | None:
    """Parse a boolean environment variable if present."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_json_file(path: Path) -> Dict[str, Any]:
    """Load a UTF-8 JSON file."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_business_config(base_dir: Path | str | None = None) -> Dict[str, Any]:
    """Load config/business_config.json with .env and environment overrides."""
    root = Path(base_dir) if base_dir else REPO_ROOT
    load_dotenv_file(root / ".env")
    config_path = root / "config" / "business_config.json"
    config = load_json_file(config_path)

    env_stop = parse_bool_env("EMERGENCY_STOP")
    if env_stop is not None:
        config["emergency_stop"] = env_stop

    env_dispatch = parse_bool_env("ALLOW_EXTERNAL_DISPATCH")
    if env_dispatch is not None:
        config["allow_external_dispatch"] = env_dispatch

    sqlite_env = os.environ.get("SQLITE_DB_PATH")
    if sqlite_env:
        config.setdefault("database", {})["sqlite_path"] = sqlite_env

    agents_cfg = config.setdefault("agents", {})
    for agent_name, agent_settings in agents_cfg.items():
        env_key = f"AGENT_{agent_name.upper()}_ENABLED"
        override = parse_bool_env(env_key)
        if override is not None:
            agent_settings["enabled"] = override

    return config


def load_services_catalogue(base_dir: Path | str | None = None) -> List[Dict[str, Any]]:
    """Load all 12 company services from config/services_catalogue.json."""
    root = Path(base_dir) if base_dir else REPO_ROOT
    data = load_json_file(root / "config" / "services_catalogue.json")
    return list(data.get("services", []))


def load_websites_config(base_dir: Path | str | None = None) -> Dict[str, Any]:
    """Load existing managed websites configuration (read-only)."""
    root = Path(base_dir) if base_dir else REPO_ROOT
    return load_json_file(root / "config" / "websites.json")
