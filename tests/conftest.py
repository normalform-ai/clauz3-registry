from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def registry_file(tmp_path: Path) -> Path:
    """A small registry with one runnable and one credentials-only entry."""
    path = tmp_path / "registry.yaml"
    path.write_text(
        """\
schema_version: 1
libraries:
- name: demo
  source: gh:org/demo
  ref: v1
  visibility: public
  clauz3: 0.3.1
- name: needs-token
  source: gh:org/needs-token
  ref: abc123
  visibility: private
  clauz3: 0.3.1
  requires_credentials: [SERVICE_TOKEN]
"""
    )
    return path
