from __future__ import annotations

import shutil
from pathlib import Path

from news_agent.skills.originals_lock import (
    OriginalsLocked,
    assert_not_original,
    audit_markdown,
    project_root,
    register_manifest,
    sha256_file,
)


def _sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "news_agent"
    shutil.copytree(project_root() / "originals", root / "originals")
    register_manifest(root)
    return root


def test_originals_are_hashed_and_not_writable(tmp_path: Path):
    root = _sandbox(tmp_path)
    report = audit_markdown("# Обзор\n\n### [12:00, 07.11.2026] — Министр — Тест\n\n**Тип материала:** А\n", root, run_id="t1")
    assert report["emit_allowed"] is True
    assert report["audit_status"] == "PASS"
    assert report["rule_registry"]["total_rules_parsed"] > 40
    assert report["protected_files_integrity"]["result"] == "OK"
    target = root / "originals" / "Темы для отбора_a1.docx"
    before = sha256_file(target)
    try:
        assert_not_original(target, root)
        raised = False
    except OriginalsLocked:
        raised = True
    assert raised
    assert sha256_file(target) == before


def test_a_changed_original_blocks_the_review(tmp_path: Path):
    root = _sandbox(tmp_path)
    target = next((root / "originals").glob("*.docx"))
    target.write_bytes(target.read_bytes() + b" ")
    report = audit_markdown("# Обзор\n", root, run_id="t2")
    assert report["emit_allowed"] is False
    assert report["audit_status"] == "BLOCKED"
    assert report["manifest_state"]["drift_detected"]


def test_a_russian_ministry_statement_is_not_emitted(tmp_path: Path):
    root = _sandbox(tmp_path)
    markdown = (
        "# Обзор [16:33; 07.11.2026 - 19:45; 07.11.2026]\n\n"
        "### [17:58, 07.11.2026] — Король Нидерландов, Виллем-Александр — Саммит\n\n"
        "заявил замглавы МИД РФ Александр Панкин.\n"
    )
    report = audit_markdown(markdown, root, run_id="t3")
    assert report["emit_allowed"] is False
    assert report["audit_status"] == "FAIL"
    assert any(item["rule_id"] == "справочник:Россия" for item in report["blocking_issues"])
    quote = report["blocking_issues"][0]["rule_quote"]
    assert "России, Белоруссии не отслеживаются" in quote
