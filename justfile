set shell := ["bash", "-cu"]

default: test

# Everything CI runs on every push: lint, types, schema validation, pytest and doctests.
test: check validate pytest

pytest:
    uv run pytest

doctest:
    uv run pytest src

check:
    uv run ruff format --check .
    uv run ruff check .
    uv run mypy

fmt:
    uv run ruff format .
    uv run ruff check --fix .

# Validate registry.yaml against its JSON Schema.
validate:
    uv run clauz3-registry validate

# List entries with their accreditation status.
list:
    uv run clauz3-registry list

# Accredit one entry (or `--all`) and write the record into registry.yaml.
accredit *args:
    uv run clauz3-registry accredit {{args}}
