from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "items.json"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def demo_items() -> list[dict]:
    if not FIXTURES.exists():
        from examples.build_demo_fixtures import main

        main()
    return json.loads(FIXTURES.read_text(encoding="utf-8"))
