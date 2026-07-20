from __future__ import annotations

import os
from pathlib import Path

import pytest

# Ensure tests use local data dir under forge package
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("FORGE_DATA_DIR", str(ROOT / "data"))
os.environ.setdefault(
    "FORGE_DATABASE_URL",
    os.environ.get("FORGE_DATABASE_URL", "postgresql+asyncpg://forge:forge@localhost:5432/forge"),
)
os.environ.setdefault("FORGE_API_KEYS", "dev-admin-key")


@pytest.fixture
def tmp_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate project vaults under a temp data dir."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    from forge.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    settings.ensure_dirs()
    return settings.projects_dir
