from __future__ import annotations

from pathlib import Path

from forge.lint.rules import lint_vault
from forge.vault.io import write_text_atomic
from forge.vault.templates import init_project


def test_sample_lints_without_errors(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    from forge.config import get_settings

    get_settings.cache_clear()
    get_settings().ensure_dirs()
    root = init_project("lintok", with_sample=True, force=True)
    issues = lint_vault(root)
    errors = [i for i in issues if i.severity == "error"]
    assert errors == []


def test_missing_wo_section_is_error(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    from forge.config import get_settings

    get_settings.cache_clear()
    get_settings().ensure_dirs()
    root = init_project("lintbad", with_sample=True, force=True)
    wo = root / "work-orders" / "phase-01" / "WO-0001.md"
    write_text_atomic(
        wo,
        """---
id: WO-0001
status: ready
phase: 1
traces_to: [REQ-CHK-001]
---

# Broken WO

## Summary

Only summary present.
""",
    )
    issues = lint_vault(root)
    assert any(i.code == "WO_SECTIONS" and i.severity == "error" for i in issues)
