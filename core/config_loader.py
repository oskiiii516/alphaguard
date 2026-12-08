"""Unified configuration loader for AlphaGuard (.env + config.yaml)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
CONFIG_FILE = PROJECT_ROOT / "config.yaml"

load_dotenv(ENV_FILE, override=False)


def load_config(config_path: Path | str | None = None) -> dict[str, Any]:
    """Load YAML business configuration with safe defaults."""
    target = Path(config_path) if config_path else CONFIG_FILE
    if not target.exists():
        return {}
    with target.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def get_db_path() -> Path:
    """Resolve SQLite database path inside project root unless overridden."""
    raw = os.getenv("ALPHAGUARD_DB_PATH", "data_store/alphaguard.db").strip()
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
