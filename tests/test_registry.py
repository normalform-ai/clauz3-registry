import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import ROOT

from clauz3_registry import registry


def test_repository_registry_is_valid() -> None:
    data = registry.load(ROOT / "registry.yaml")
    assert data["libraries"], "the registry should not be empty"


def test_entry_names_match_their_repositories() -> None:
    data = registry.load(ROOT / "registry.yaml")
    for library in data["libraries"]:
        assert library["source"].endswith("/" + library["name"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"source": "https://github.com/org/demo"}, "does not match"),
        ({"visibility": "internal"}, "is not one of"),
        ({"clauz3": "main"}, "does not match"),
        ({"description": "copied text"}, "Additional properties"),
        ({"accreditation": {"status": "great"}}, "is not valid under any"),
    ],
)
def test_schema_rejects(registry_file: Path, change: dict[str, object], message: str) -> None:
    data = yaml.safe_load(registry_file.read_text())
    data["libraries"][0].update(change)
    with pytest.raises(registry.RegistryError, match=message):
        registry.validate(data)


def test_duplicate_names_rejected(registry_file: Path) -> None:
    data = yaml.safe_load(registry_file.read_text())
    data["libraries"].append(dict(data["libraries"][0]))
    with pytest.raises(registry.RegistryError, match="duplicate entry names: demo"):
        registry.validate(data)


def test_save_round_trips_with_header(registry_file: Path) -> None:
    data = registry.load(registry_file)
    registry.save(data, registry_file)
    assert registry_file.read_text().startswith("# clauz3 trusted-layer library registry")
    assert registry.load(registry_file) == data


def test_validation_does_not_need_linkml() -> None:
    """The default path validates with the committed JSON Schema alone."""
    code = (
        "import sys; from clauz3_registry import cli, registry; "
        f"registry.load(__import__('pathlib').Path({str(ROOT / 'registry.yaml')!r})); "
        "assert not [m for m in sys.modules if m.startswith('linkml')]"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
