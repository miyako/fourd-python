"""Runs the code of the tutorial."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

TUTORIAL = Path(__file__).parent.parent / "docs" / "tutorial.md"


@pytest.mark.skipif(
    not all(map(importlib.util.find_spec, ("sqlalchemy", "pandas"))), reason="needs SQLAlchemy and pandas"
)
def test_tutorial(address, monkeypatch):
    monkeypatch.delenv("FOURD_USER", raising=False)
    monkeypatch.delenv("FOURD_PASSWORD", raising=False)
    host, port = address
    blocks = re.findall(r"^```python\n(.*?)^```$", TUTORIAL.read_text("utf-8"), re.M | re.S)
    assert len(blocks) > 5
    names: dict[str, object] = {}
    for block in blocks:
        code = block.replace("19812", str(port)).replace("localhost", host)
        exec(compile(code, TUTORIAL.name, "exec"), names)
