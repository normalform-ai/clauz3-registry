import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from clauz3_registry import registry
from clauz3_registry.cli import app

runner = CliRunner()


def test_validate(registry_file: Path) -> None:
    result = runner.invoke(app, ["validate", "--registry", str(registry_file)])
    assert result.exit_code == 0, result.output
    assert "2 entries, valid" in result.output


def test_validate_rejects_bad_registry(tmp_path: Path) -> None:
    path = tmp_path / "registry.yaml"
    path.write_text("schema_version: 1\nlibraries:\n- name: x\n")
    result = runner.invoke(app, ["validate", "--registry", str(path)])
    assert result.exit_code != 0
    assert isinstance(result.exception, registry.RegistryError)


def test_list(registry_file: Path) -> None:
    result = runner.invoke(app, ["list", "--registry", str(registry_file)])
    assert result.exit_code == 0, result.output
    assert "demo (public) @ v1" in result.output
    assert "not yet accredited" in result.output


def test_accredit_needs_names_or_all(registry_file: Path) -> None:
    result = runner.invoke(app, ["accredit", "--registry", str(registry_file)])
    assert result.exit_code == 2


def test_accredit_credentials_entry_writes_record(registry_file: Path, tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    args = [
        "accredit",
        "needs-token",
        "--registry",
        str(registry_file),
        "--report",
        str(report),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    record = registry.entry(registry.load(registry_file), "needs-token")["accreditation"]
    assert record["status"] == "credentials-required"
    assert json.loads(report.read_text())["needs-token"]["accreditation"] == record


def test_accredit_skips_private_without_token(registry_file: Path) -> None:
    args = [
        "accredit",
        "needs-token",
        "--skip-private",
        "--registry",
        str(registry_file),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "::notice title=Skipped needs-token::" in result.output
    assert "accreditation" not in registry.entry(registry.load(registry_file), "needs-token")


def test_changed(registry_file: Path, tmp_path: Path) -> None:
    base = tmp_path / "base.yaml"
    data = yaml.safe_load(registry_file.read_text())
    data["libraries"][0]["ref"] = "v0"
    base.write_text(yaml.safe_dump(data))
    result = runner.invoke(app, ["changed", str(base), "--registry", str(registry_file)])
    assert result.output.split() == ["demo"]


def test_changed_against_empty_base(registry_file: Path, tmp_path: Path) -> None:
    base = tmp_path / "base.yaml"
    base.write_text("")
    result = runner.invoke(app, ["changed", str(base), "--registry", str(registry_file)])
    assert result.output.split() == ["demo", "needs-token"]


def test_regressions(registry_file: Path, tmp_path: Path) -> None:
    data = registry.load(registry_file)
    accredited = {
        "status": "accredited",
        "clauz3": "0.3.1",
        "date": "2026-12-01",
        "commit": "v1",
        "runner": "ci",
    }
    registry.entry(data, "demo")["accreditation"] = accredited
    registry.save(data, registry_file)
    report = tmp_path / "report.json"
    failed = {
        **accredited,
        "status": "failed",
        "clauz3": "0.4.0",
        "detail": "tests failed",
    }
    report.write_text(json.dumps({"demo": {"accreditation": failed}}))
    body = tmp_path / "body.md"
    args = [
        "regressions",
        str(report),
        "--registry",
        str(registry_file),
        "--output",
        str(body),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert "**demo**: accredited against clauz3 0.3.1, failed against 0.4.0" in body.read_text()

    report.write_text(json.dumps({"demo": {"accreditation": accredited}}))
    result = runner.invoke(app, ["regressions", str(report), "--registry", str(registry_file)])
    assert result.exit_code == 0
    assert "no regressions" in result.output
