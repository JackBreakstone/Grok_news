PYTHONPATH := src
export PYTHONPATH

.PHONY: install test lint typecheck fixtures demo

install:
	pip install -e ".[dev]"

fixtures:
	python examples/build_demo_fixtures.py

test: fixtures
	pytest -q

lint:
	ruff check src tests

typecheck:
	mypy src

demo: fixtures
	python -m news_agent --config config.example.yaml --fixtures tests/fixtures/items.json --mock-llm --since "2026-11-03 15:00" --until "2026-11-04 15:00" --output examples/obzor.md --json-output examples/review.json --database data/demo.sqlite
