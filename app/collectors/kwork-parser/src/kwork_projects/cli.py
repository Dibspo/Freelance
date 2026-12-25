"""Human-readable output and JSON export for the reusable package."""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .config import Settings, load_cookie
from .models import RunResult
from .service import collect, process_html
from .transport import KworkClient


def main(argv: list[str] | None = None) -> int:
    """Run CLI; return 0 on success, 1 on data/network errors, 2 on input errors."""
    parser = argparse.ArgumentParser(description="Проекты Kwork: поиск и локальный фильтр")
    parser.add_argument("--category", type=int)
    parser.add_argument("--search", help="Серверный keyword; независимо от локальных слов")
    parser.add_argument("--keyword", action="append", default=[])
    parser.add_argument("--mode", choices=["AND", "OR"], default="OR")
    parser.add_argument("--field", action="append", choices=["title", "description"])
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--html", type=Path, help="Разобрать локальный HTML без сети")
    parser.add_argument("--json", type=Path, help="Путь JSON-отчёта")
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--no-env-proxy", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        settings = Settings(
            category=args.category, search=args.search, keywords=tuple(args.keyword),
            mode=args.mode, fields=tuple(args.field or ["title", "description"]),
            cookie=load_cookie(args.env_file), timeout=args.timeout,
            interval=args.interval, retries=args.retries, trust_env=not args.no_env_proxy,
        )

        async def run() -> RunResult:
            async with KworkClient(settings) as client:
                return await collect(client)

        result = (
            process_html(args.html.read_text(encoding="utf-8-sig"), settings)
            if args.html else asyncio.run(run())
        )
        if args.json:
            args.json.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        for project in result.projects:
            print(f"[{project.id}] {project.title}")
            print(f"  {project.url} | Бюджет: {project.desired_budget}")
            print(f"  Совпадения: {', '.join(project.matched_keywords)}")
        print(f"Обработано: {result.processed}; найдено: {result.matched}; "
              f"дубликатов: {result.duplicates}; время: {result.elapsed_seconds:.3f} с")
        print("Ошибки: " + json.dumps(result.errors, ensure_ascii=False))
        return 1 if result.errors else 0
    except (ValueError, OSError):
        print('{"event":"input_error","message":"Проверьте параметры и файлы"}',
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
