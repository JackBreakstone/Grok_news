from __future__ import annotations

import argparse
import json
import os
import threading
from pathlib import Path

from news_agent.runner import run_agent
from news_agent.timeutil import parse_dt


def write_status(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="news_agent.job")
    parser.add_argument("--since", required=True)
    parser.add_argument("--until", required=True)
    parser.add_argument("--status", required=True)
    parser.add_argument("--database", required=True)
    args = parser.parse_args(argv)
    status_path = Path(args.status)
    gate = threading.Lock()
    state = {
        "status": "running",
        "pid": os.getpid(),
        "done": 0,
        "total": 0,
        "source": "",
        "items": 0,
        "message": "Открываю реестр источников",
        "empty": False,
        "statements": 0,
        "dropped": 0,
        "checked": 0,
        "failed": 0,
        "markdown": "",
        "error": "",
        "since": args.since[:16],
        "until": args.until[:16],
    }
    write_status(status_path, state)

    def progress(done: int, total: int, source: str, items: int) -> None:
        with gate:
            state.update(
                {
                    "status": "running",
                    "done": done,
                    "total": total,
                    "source": source,
                    "items": items,
                    "message": f"Источник {done} из {total}: {source}. Материалов в периоде: {items}",
                }
            )
            write_status(status_path, state)

    def note(message: str) -> None:
        with gate:
            state["status"] = "running"
            state["message"] = message
            write_status(status_path, state)

    api_key = os.environ.get("NEWS_AGENT_LLM_API_KEY") or os.environ.get("XAI_API_KEY") or ""
    stats: dict = {}
    try:
        review = run_agent(
            database=args.database,
            since=parse_dt(args.since),
            until=parse_dt(args.until),
            live=True,
            llm_mode="live" if api_key else "none",
            api_key=api_key,
            base_url=os.environ.get("NEWS_AGENT_LLM_BASE_URL") or "https://api.x.ai/v1",
            model=os.environ.get("NEWS_AGENT_LLM_MODEL") or "grok-4",
            x_bearer=os.environ.get("NEWS_AGENT_X_BEARER_TOKEN") or "",
            on_progress=progress,
            on_note=note,
            stats=stats,
            rps=1.0,
        )
    except Exception as exc:
        state.update({"status": "error", "error": str(exc), "message": "Прогон остановился с ошибкой"})
        write_status(status_path, state)
        return 1
    from collections import Counter

    reasons = Counter(line.split(": ", 1)[-1] for line in review.dropped)
    top = ", ".join(f"{name} ({count})" for name, count in reasons.most_common(4))
    statements = sum(len(group.get("blocks") or []) for group in review.groups) + len(review.additional)
    names = stats.get("failed_names") or []
    failed_list = f" Не открылись: {'; '.join(names)}." if names else ""
    reprints = int(stats.get("reprints") or 0)
    originals = int(stats.get("originals") or 0)
    youtube = int(stats.get("youtube") or 0)
    google_hits = int(stats.get("google") or 0)
    search_note = ""
    if reprints:
        search_note = f" Перепечаток {reprints}, первоисточник найден у {originals}."
        if youtube:
            search_note += f" Из них на YouTube: {youtube}."
        if google_hits:
            search_note += f" В Google: {google_hits}."
    if review.withheld:
        search_note += f" Не включено после проверки подлинности: {len(review.withheld)}."
    if review.errors:
        search_note += f" В отчёте об ошибках, фейк: {len(review.errors)}."
    state.update(
        {
            "status": "done",
            "empty": review.empty,
            "statements": statements,
            "dropped": len(review.dropped),
            "checked": stats.get("checked", state.get("total", 0)),
            "failed": stats.get("failed", 0),
            "items": state.get("items", 0),
            "markdown": review.markdown,
            "message": (
                f"Готово. Источников {stats.get('checked', 0)}, "
                f"не открылись {stats.get('failed', 0)}, "
                f"материалов {state.get('items', 0)}, "
                f"в файл прошло {statements}."
                + failed_list
                + search_note
                + (f" Отсеяно: {top}." if top else "")
            ),
            "error": "",
        }
    )
    write_status(status_path, state)
    archive_review(status_path, review.markdown)
    return 0


def publish_markdown(stem: str, markdown: str, message: str) -> None:
    """Write a finished file into the repo and push that folder only."""
    folder = Path("/workspace/news_agent/reviews")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stem}.md").write_text(markdown, encoding="utf-8")
    try:
        import subprocess

        subprocess.run(["git", "-C", "/workspace", "add", "--", "news_agent/reviews"], check=False, timeout=30)
        staged = subprocess.run(
            ["git", "-C", "/workspace", "diff", "--cached", "--quiet", "--", "news_agent/reviews"],
            check=False,
            timeout=30,
        )
        if staged.returncode == 0:
            return
        subprocess.run(["git", "-C", "/workspace", "commit", "-m", message], check=False, timeout=30)
        subprocess.run(["git", "-C", "/workspace", "push", "origin", "main"], check=False, timeout=60)
    except Exception:
        return


def archive_review(status_path: Path, markdown: str) -> None:
    """Keep the finished review in the git repo, not only in the ignored run folder."""
    if not markdown.startswith("# Обзор"):
        return
    publish_markdown(status_path.stem, markdown, f"Сохранить обзор {status_path.stem}.")


if __name__ == "__main__":
    raise SystemExit(main())
