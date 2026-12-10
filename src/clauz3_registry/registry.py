"""Load, validate and save the registry index (``registry.yaml``).

The registry is one YAML file holding every library entry. People write an
entry's source, ref, visibility and clauz3 pin; the accreditation runner writes
its ``domains`` and ``accreditation`` record. Descriptions are never copied
here: each library keeps them in its own ``cz3tools/<domain>/clauz3.yaml``.

>>> data = {"schema_version": 1, "libraries": [
...     {"name": "demo", "source": "gh:org/demo", "ref": "v1",
...      "visibility": "public", "clauz3": "0.3.1"}]}
>>> validate(data)
>>> entry(data, "demo")["ref"]
'v1'
"""

import json
from importlib.resources import files
from pathlib import Path
from typing import Any, cast

import yaml
from jsonschema import Draft202012Validator

REGISTRY = Path("registry.yaml")

HEADER = """\
# clauz3 trusted-layer library registry. Its schema is
# schema/registry.linkml.yaml (generated JSON Schema:
# src/clauz3_registry/registry.schema.json). Write name, source, ref,
# visibility and clauz3 by hand; `domains` and `accreditation` are written by
# `clauz3-registry accredit` and must not be edited by hand.
"""

Entry = dict[str, Any]
Registry = dict[str, Any]


class RegistryError(ValueError):
    """The registry does not match its schema or names an unknown entry."""


def schema() -> dict[str, Any]:
    """The registry's JSON Schema, generated from schema/registry.linkml.yaml.

    Only this committed file is needed to validate; LinkML is not imported.

    >>> schema()["$comment"].startswith("Generated from schema/registry.linkml.yaml")
    True
    """
    text = (files("clauz3_registry") / "registry.schema.json").read_text()
    return cast(dict[str, Any], json.loads(text))


def validate(data: Registry) -> None:
    """Raise :class:`RegistryError` listing every schema violation.

    >>> validate({"schema_version": 1, "libraries": [{"name": "x"}]})
    Traceback (most recent call last):
    ...
    clauz3_registry.registry.RegistryError: libraries/0: 'source' is a required property; ...
    """
    validator = Draft202012Validator(schema())
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        raise RegistryError(
            "; ".join(
                f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors
            )
        )
    names = [library["name"] for library in data["libraries"]]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise RegistryError(f"duplicate entry names: {', '.join(duplicates)}")


def load(path: Path = REGISTRY) -> Registry:
    """Read and validate the registry at ``path``."""
    data = cast(Registry, yaml.safe_load(path.read_text()))
    validate(data)
    return data


def dump(data: Registry) -> str:
    """Serialise the registry with its header, keys in authored order.

    >>> print(dump({"schema_version": 1, "libraries": []}).splitlines()[-1])
    libraries: []
    """
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=88)
    return HEADER + body


def save(data: Registry, path: Path = REGISTRY) -> None:
    """Validate and write the registry to ``path``."""
    validate(data)
    path.write_text(dump(data))


def entry(data: Registry, name: str) -> Entry:
    """The entry called ``name``.

    >>> entry({"libraries": []}, "missing")
    Traceback (most recent call last):
    ...
    clauz3_registry.registry.RegistryError: no registry entry named 'missing'
    """
    for library in data["libraries"]:
        if library["name"] == name:
            return cast(Entry, library)
    raise RegistryError(f"no registry entry named {name!r}")


def changed_entries(base: Registry, head: Registry) -> list[str]:
    """Names of entries that are new in ``head`` or differ from ``base``.

    Any difference counts, including a hand edit to an accreditation record,
    so CI re-accredits rather than trusting an edited record.

    >>> a = {"libraries": [{"name": "x", "ref": "1"}, {"name": "y", "ref": "1"}]}
    >>> b = {"libraries": [{"name": "x", "ref": "2"}, {"name": "y", "ref": "1"},
    ...                    {"name": "z", "ref": "1"}]}
    >>> changed_entries(a, b)
    ['x', 'z']
    """
    before = {library["name"]: library for library in base["libraries"]}
    return [
        library["name"] for library in head["libraries"] if before.get(library["name"]) != library
    ]
