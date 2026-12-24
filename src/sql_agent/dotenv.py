"""Minimal .env support (KEY=VALUE lines) so keys never need to be typed in commands."""

from __future__ import annotations

import os
from pathlib import Path


def read_dotenv(path: Path = Path(".env")) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            if value.strip():
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_dotenv(path: Path = Path(".env")) -> None:
    """Copy .env into the environment; variables that are already set win."""
    for key, value in read_dotenv(path).items():
        os.environ.setdefault(key, value)
