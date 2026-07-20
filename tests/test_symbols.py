from __future__ import annotations

from pathlib import Path

from forge.index.symbols import extract_symbols, language_for


def test_extract_python_symbols(tmp_path: Path):
    p = tmp_path / "app.py"
    text = '''
class CheckoutPage:
    pass

async def create_session():
    return 1

def helper():
    return 2
'''
    p.write_text(text, encoding="utf-8")
    syms = extract_symbols(p, text, language_for(p))
    names = {s.name for s in syms}
    assert "CheckoutPage" in names
    assert "create_session" in names
    assert "helper" in names
