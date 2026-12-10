set shell := ["bash", "-cu"]

default: test

# Everything CI runs on every push: lint, types, schema freshness and
# validation, pytest and doctests.
test: check schema-check validate pytest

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

# Regenerate the JSON Schema from schema/registry.linkml.yaml. LinkML runs in
# an isolated environment (also available as the `linkml` extra); nothing
# else needs it.
schema:
    uv run --no-project --with linkml==1.12.0 python scripts/registry-schema.py

# Fail if the committed JSON Schema does not match the LinkML source.
schema-check:
    uv run --no-project --with linkml==1.12.0 python scripts/registry-schema.py --check

# Validate registry.yaml against its JSON Schema.
validate:
    uv run clauz3-registry validate

# List entries with their accreditation status.
list:
    uv run clauz3-registry list

# Accredit one entry (or `--all`) and write the record into registry.yaml.
accredit *args:
    uv run clauz3-registry accredit {{args}}
