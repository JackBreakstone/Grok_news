from __future__ import annotations

import argparse
from pathlib import Path

from news_agent.config import load_config
from news_agent.logging import configure_logging
from news_agent.runner import run_agent
from news_agent.timeutil import parse_dt


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="news_agent", description="Мониторинг заявлений по конфликту на Украине")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--since", help="Начало периода, UTC+3, если пояс не указан. Пример: 2026-11-03 15:00")
    parser.add_argument("--until", help="Конец периода, UTC+3, если пояс не указан")
    parser.add_argument("--output", help="Путь к Markdown-обзору")
    parser.add_argument("--json-output", help="Путь к JSON той же сборки")
    parser.add_argument("--database")
    parser.add_argument("--fixtures", help="JSON с сырыми материалами вместо живого сбора")
    parser.add_argument("--live", action="store_true", help="Читать включённые источники из реестра")
    parser.add_argument("--dry-run", action="store_true", help="Посчитать обзор, не записывая состояние")
    parser.add_argument("--mock-llm", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--activate-candidates", action="store_true")
    parser.add_argument("--schedule", help="Интервал вроде 30m, 2h, 1d")
    parser.add_argument("--log-level", default=None)
    return parser


def _normalize_when(value: str | None):
    if not value:
        return None
    return parse_dt(value.replace(" ", "T") if "T" not in value and len(value) == 16 else value)


def execute(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config if Path(args.config).exists() else None)
    level = args.log_level or cfg.log_level
    configure_logging(level)
    if args.no_llm:
        mode = "none"
    elif args.mock_llm:
        mode = "mock"
    elif args.live and cfg.llm_provider == "live":
        mode = "live"
    else:
        mode = cfg.llm_provider
    fixtures = args.fixtures or (cfg.fixtures_path if not args.live else "")
    live = args.live or (cfg.ingestion_mode == "live" and not fixtures)

    def once() -> None:
        review = run_agent(
            database=args.database or cfg.database,
            since=_normalize_when(args.since),
            until=_normalize_when(args.until),
            fixtures_path=fixtures or None,
            live=live,
            llm_mode=mode,
            dry_run=args.dry_run,
            activate_candidates=args.activate_candidates or cfg.activate_candidates,
            api_key=cfg.llm_api_key,
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            user_agent=cfg.user_agent,
            rps=cfg.rate_limit_rps,
            respect_robots=cfg.respect_robots,
            x_bearer=cfg.x_bearer_token,
        )
        output = args.output or cfg.output
        if not args.dry_run:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(review.markdown, encoding="utf-8")
        else:
            print(review.markdown)
        if args.json_output:
            target = Path(args.json_output)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(review.model_dump_json(indent=2), encoding="utf-8")
        if args.dry_run:
            return
        print(f"wrote {output}")

    if args.schedule:
        from news_agent.scheduling.jobs import start_schedule

        start_schedule(args.schedule, once)
        return 0
    once()
    return 0


def main() -> None:
    raise SystemExit(execute())
