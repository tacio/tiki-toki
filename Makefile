.PHONY: check lint typecheck test dev install uninstall

check: lint typecheck test

# The dev environment sees the system PyGObject so `uv run tt daemon` works.
dev:
	test -d .venv || uv venv --system-site-packages --python /usr/bin/python3
	uv sync

lint: dev
	uv run ruff check src tests

typecheck: dev
	uv run mypy

test: dev
	uv run pytest

install:
	scripts/install.sh --apply

uninstall:
	scripts/install.sh --uninstall
