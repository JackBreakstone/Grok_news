from __future__ import annotations

import json
from datetime import datetime

from news_agent.checkpoint import digest, write_checkpoint
from news_agent.models import Statement
from news_agent.resume import pending_status
from news_agent.runner import _translate_kept
from news_agent.timeutil import UTC3


def test_a_saved_translation_is_not_requested_again():
    original = "The minister said the corridor stays open."
    statement = Statement(
        statement_key="s",
        event_key="e",
        author_label="Министр",
        material_type="A",
        reliability="ПОДТВЕРЖДЕНО",
        quote_original=original,
        quote_valid=True,
        language="en",
        statement_time=datetime(2026, 11, 11, 12, tzinfo=UTC3),
    )
    _translate_kept(
        [statement],
        api_key="",
        base_url="",
        model="",
        on_note=None,
        translations={digest(original): "Министр сказал, что коридор остаётся открытым."},
    )
    assert statement.quote_translation.startswith("Министр сказал")


def test_a_dead_run_with_a_checkpoint_is_pending(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    status = runs / "abc.json"
    status.write_text(
        json.dumps({"status": "running", "pid": 999999, "since": "2026-11-11T08:00", "until": "2026-11-11T18:20"}),
        encoding="utf-8",
    )
    write_checkpoint(runs / "abc.checkpoint.json", [{"item_id": "1", "text": "x"}], {})
    monkeypatch.setattr("news_agent.resume.RUNS", runs)
    assert pending_status() == status


def test_a_finished_run_is_not_pending(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    status = runs / "abc.json"
    status.write_text(json.dumps({"status": "done", "pid": 1, "since": "a", "until": "b"}), encoding="utf-8")
    write_checkpoint(runs / "abc.checkpoint.json", [{"item_id": "1"}], {})
    monkeypatch.setattr("news_agent.resume.RUNS", runs)
    assert pending_status() is None
