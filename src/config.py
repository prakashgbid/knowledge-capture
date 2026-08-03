"""Central configuration loader for Knowledge Capture.

Loads config/config.yaml (falling back to the committed example), expands ``~``
and ``$ENV`` references, and loads secrets from a .env file. All machine-,
organisation-, and person-specific values live in these files — never in code.

Usage:
    from src.config import CONFIG
    CONFIG["llm"]["model"]
    CONFIG.path("storage.data_dir")        # -> expanded absolute Path
    CONFIG.get("integrations.jira.enabled", default=False)
"""
from __future__ import annotations

import os
import pathlib
from typing import Any

try:
    import yaml
except ImportError as e:  # pragma: no cover
    raise SystemExit("PyYAML is required: pip install -r requirements.txt") from e

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_CONFIG_DIR = _REPO_ROOT / "config"


def _load_env(path: pathlib.Path) -> None:
    """Minimal .env loader (KEY=VALUE lines) -> os.environ (no overwrite)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expandvars(os.path.expanduser(value))
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


class Config(dict):
    """dict with dotted-path helpers and ~/$ENV expansion."""

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self
        for part in dotted.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node

    def path(self, dotted: str) -> pathlib.Path:
        raw = self.get(dotted)
        if raw is None:
            raise KeyError(f"config path not set: {dotted}")
        return pathlib.Path(os.path.expandvars(os.path.expanduser(str(raw))))


def _read() -> Config:
    _load_env(_REPO_ROOT / ".env")
    cfg_file = _CONFIG_DIR / "config.yaml"
    if not cfg_file.exists():
        cfg_file = _CONFIG_DIR / "config.example.yaml"  # safe fallback
    data = yaml.safe_load(cfg_file.read_text()) or {}
    return Config(_expand(data))


CONFIG: Config = _read()
"""Loaded, expanded configuration (import this)."""
