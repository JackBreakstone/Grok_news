"""Start an unfinished run again after the process or the machine died."""

from __future__ import annotations

import json
import os
from pathlib import Path

from news_agent.checkpoint import checkpoint_file

RUNS = Path("/workspace/news_agent/data/runs")
DATABASE = "/workspace/news_agent/data/live.sqlite"


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    cmdline = Path(f"/proc/{pid}/cmdline")
    if not cmdline.exists():
        return False
    try:
        text = cmdline.read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        return False
    return "news_agent.job" in text


def pending_status() -> Path | None:
    """The newest run that stopped before the file was written and can continue."""
    if not RUNS.is_dir():
        return None
    candidates: list[tuple[float, Path]] = []
    for path in RUNS.glob("*.json"):
        if path.name == "current" or path.name.endswith(".checkpoint.json"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("status") not in {"running", "interrupted"}:
            continue
        if _alive(data.get("pid")):
            continue
        if not checkpoint_file(path).is_file():
            continue
        if not data.get("since") or not data.get("until"):
            continue
        candidates.append((path.stat().st_mtime, path))
    if not candidates:
        return None
    candidates.sort()
    return candidates[-1][1]


def launch(status_path: Path) -> int:
    import subprocess

    data = json.loads(status_path.read_text(encoding="utf-8"))
    log = open(status_path.with_suffix(".log"), "a", encoding="utf-8")  # noqa: SIM115
    env = dict(os.environ)
    env["PYTHONPATH"] = "/workspace/news_agent/src"
    env["PYTHONUNBUFFERED"] = "1"
    env["NEWS_AGENT_LLM_API_KEY"] = os.environ.get("NEWS_AGENT_LLM_API_KEY") or os.environ.get("XAI_API_KEY") or ""
    process = subprocess.Popen(
        [
            "python3",
            "-m",
            "news_agent.job",
            "--since",
            data["since"],
            "--until",
            data["until"],
            "--status",
            str(status_path),
            "--database",
            DATABASE,
            "--resume",
        ],
        cwd="/workspace/news_agent",
        env=env,
        start_new_session=True,
        stdout=log,
        stderr=log,
    )
    return process.pid


def job_running() -> bool:
    for name in os.listdir("/proc"):
        if name.isdigit() and _alive(int(name)):
            return True
    return False


def main() -> int:
    if job_running():
        return 0
    status_path = pending_status()
    if status_path is None:
        return 0
    launch(status_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
