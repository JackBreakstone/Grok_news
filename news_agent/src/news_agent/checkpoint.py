"""A run can be killed without an exception. The checkpoint is what lets it continue."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def checkpoint_file(status_path: Path) -> Path:
    return status_path.with_name(status_path.stem + ".checkpoint.json")


def digest(text: str) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


def write_checkpoint(path: Path, items: list[dict], translations: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps({"items": items, "translations": translations}, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def read_checkpoint(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("items", [])
    data.setdefault("translations", {})
    return data
