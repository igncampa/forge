from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Isolate default test runtime from the repository's ./data directory and forge.db.
_TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="forge-pytest-"))
atexit.register(lambda: shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True))

os.environ["FORGE_DATA_DIR"] = str(_TEST_TMP_DIR / "data")
os.environ["FORGE_DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_TMP_DIR / 'test.db'}"
os.environ.setdefault("FORGE_API_KEYS", "dev-admin-key")
os.environ["FORGE_REDIS_URL"] = ""


@pytest.fixture
def tmp_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate project vaults under a temp data dir."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    monkeypatch.setenv("FORGE_DATABASE_URL", "")
    from forge.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    settings.ensure_dirs()
    return settings.projects_dir
