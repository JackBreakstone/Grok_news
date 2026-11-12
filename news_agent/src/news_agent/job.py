from __future__ import annotations

import argparse
import json
import os
import signal
import threading
from pathlib import Path

from news_agent.checkpoint import checkpoint_file, read_checkpoint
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
    parser.add_argument("--resume", action="store_true")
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
    checkpoint = checkpoint_file(status_path)
    resumed_items = None
    resumed_translations = None
    if args.resume:
        if not checkpoint.is_file():
            state.update({"status": "error", "error": "Нет сохранённого сбора", "message": "Продолжить нечего"})
            write_status(status_path, state)
            return 1
        saved = read_checkpoint(checkpoint)
        resumed_items = saved["items"]
        resumed_translations = saved["translations"]
        state["items"] = len(resumed_items)
        state["message"] = f"Продолжаю с сохранённого сбора, материалов {len(resumed_items)}"
        write_status(status_path, state)

    def _interrupt(_signum, _frame) -> None:
        state["status"] = "interrupted"
        state["message"] = "Прогон прерван. Он продолжится с сохранённого сбора."
        write_status(status_path, state)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _interrupt)
    signal.signal(signal.SIGINT, _interrupt)

    def progress(done: int, total: int, source: str, items: int) -> None:
        with gate:
            state.update(
                {
                    "status": "running",
                    "done": done,
                    "total": total,
                    "source": source,
                    "items": items,
                    "message": "Идёт отбор",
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
            items=resumed_items,
            live=resumed_items is None,
            llm_mode="live" if api_key else "none",
            api_key=api_key,
            base_url=os.environ.get("NEWS_AGENT_LLM_BASE_URL") or "https://api.x.ai/v1",
            model=os.environ.get("NEWS_AGENT_LLM_MODEL") or "grok-4",
            x_bearer=os.environ.get("NEWS_AGENT_X_BEARER_TOKEN") or "",
            on_progress=progress,
            on_note=note,
            stats=stats,
            rps=1.0,
            checkpoint_path=str(checkpoint),
            translations=resumed_translations,
        )
    except Exception as exc:
        state.update({"status": "error", "error": str(exc), "message": "Прогон остановился с ошибкой"})
        write_status(status_path, state)
        return 1
    from collections import Counter

    reasons = Counter(line.split(": ", 1)[-1] for line in review.dropped)
    top = ", ".join(f"{name} ({count})" for name, count in reasons.most_common(4))
    statements = sum(len(group.get("blocks") or []) for group in review.groups) + len(review.additional)
    report = service_report(args.since[:16], args.until[:16], stats, review, statements, top)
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
            "message": "Готово",
            "error": "",
        }
    )
    write_status(status_path, state)
    from news_agent.skills.originals_lock import audit_markdown

    decision = audit_markdown(review.markdown, run_id=status_path.stem)
    if not decision.get("emit_allowed"):
        state["markdown"] = ""
        state["message"] = "Аудит оригиналов: " + decision.get("audit_status", "FAIL")
        state["error"] = "; ".join(decision.get("notes") or [])[:500]
        write_status(status_path, state)
        return 0
    archive_review(status_path, review.markdown)
    publish_markdown(period_stem(args.since[:16], args.until[:16]), report, "Сохранить служебный отчёт.", folder="news_agent/reports")
    return 0


def period_stem(since: str, until: str) -> str:
    def piece(value: str) -> str:
        date, time = value.split("T", 1)
        year, month, day = date.split("-")
        return f"{time.replace(':', '.')}_{day}.{month}.{year}"

    return f"обзор_{piece(since)}-{piece(until)}"


def service_report(since: str, until: str, stats: dict, review, statements: int, top: str) -> str:
    opened = list(stats.get("opened") or [])
    failed = list(stats.get("failed_names") or [])
    lines = [
        "# Служебный отчёт",
        "",
        f"Период: {since.replace('T', ' ')} — {until.replace('T', ' ')} мск",
        "",
        f"Источников просмотрено: {stats.get('checked', 0)}",
        "Маршрут сбора: сначала приоритет 1 и RSS; Россия и Беларусь в маршрут не входят.",
        f"Не открылись: {stats.get('failed', 0)}",
        f"Материалов в периоде: {stats.get('items', 0)}",
        f"В файл прошло: {statements}",
        f"Отсеяно: {len(review.dropped)}",
        "Навыки прогона: маршрут по реестру, запросы, фильтр персон, дословная цитата, защита от склейки, поиск первоисточника (сайт, Google, YouTube), говорящий, антифейк, сверка с оригиналами правил.",
    ]
    if top:
        lines.append(f"Частые причины отсева: {top}")
    reprints = int(stats.get("reprints") or 0)
    if reprints:
        lines.append(
            f"Перепечаток: {reprints}. Первоисточник найден: {int(stats.get('originals') or 0)}. "
            f"На YouTube: {int(stats.get('youtube') or 0)}. В Google: {int(stats.get('google') or 0)}."
        )
    lines.extend(["", "## Не открылись", ""])
    lines.extend(f"- {name}" for name in failed)
    if not failed:
        lines.append("- нет")
    lines.extend(["", "## Открылись", ""])
    if opened:
        lines.extend(f"- {item['name']} — материалов {item['items']}" for item in opened)
    else:
        lines.append("- список открытых источников не записан")
    lines.extend(["", "## Отсеяно", ""])
    lines.extend(f"- {line}" for line in review.dropped)
    if not review.dropped:
        lines.append("- нет")
    if review.withheld:
        lines.extend(["", "## Не включено после проверки подлинности", ""])
        lines.extend(f"- {line}" for line in review.withheld)
    if review.errors:
        lines.extend(["", "## Ошибки и признаки фейка", ""])
        lines.extend(f"- {line}" for line in review.errors)
    lines.append("")
    return "\n".join(lines)


def publish_markdown(stem: str, markdown: str, message: str, folder: str = "news_agent/reviews") -> None:
    """Write a finished file into the repo and push that folder only."""
    path = Path("/workspace") / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{stem}.md").write_text(markdown, encoding="utf-8")
    try:
        import subprocess

        subprocess.run(["git", "-C", "/workspace", "add", "--", folder], check=False, timeout=30)
        staged = subprocess.run(
            ["git", "-C", "/workspace", "diff", "--cached", "--quiet", "--", folder],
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
