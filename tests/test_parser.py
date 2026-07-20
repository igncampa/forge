from __future__ import annotations

from pathlib import Path

from forge.vault.parser import parse_vault
from forge.vault.templates import init_project


def test_parse_sample_project(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    from forge.config import get_settings

    get_settings.cache_clear()
    get_settings().ensure_dirs()

    root = init_project("sample", with_sample=True, force=True)
    result = parse_vault(root)

    types = {e.type for e in result.entities}
    assert "feature_requirement" in types
    assert "requirement" in types
    assert "acceptance_criterion" in types
    assert "work_order" in types
    assert "feature_blueprint" in types
    assert "foundation_blueprint" in types

    reqs = [e for e in result.entities if e.type == "requirement"]
    acs = [e for e in result.entities if e.type == "acceptance_criterion"]
    assert len(reqs) == 2
    assert len(acs) == 4

    wo = next(e for e in result.entities if e.external_key == "WO-0001")
    assert wo.data["status"] == "ready"

    traces = [e for e in result.edges if e.type == "TRACES_TO" and e.src_key[1] == "WO-0001"]
    assert len(traces) >= 2

    components = next(e for e in result.entities if e.external_key == "BP-F-checkout").data["components"]
    assert any(c.get("name") == "CheckoutPage" for c in components)
