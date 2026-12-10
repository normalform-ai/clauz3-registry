from pathlib import Path

import pytest
import tomlkit

from clauz3_registry import accredit


@pytest.mark.parametrize(
    "pyproject",
    [
        '[project]\nname = "a"\ndependencies = ["clauz3"]\n'
        '[tool.uv.sources]\nclauz3 = { path = "../clauz3", editable = true }\n',
        '[project]\nname = "b"\ndependencies = ["clauz3 @ git+https://github.com/normalform-ai/clauz3@abc"]\n',
        '[project]\nname = "c"\ndependencies = ["clauz3>=0.3"]\n'
        '[tool.uv]\noverride-dependencies = ["clauz3==0.1", "z3-solver<5"]\n',
    ],
)
def test_pin_clauz3(tmp_path: Path, pyproject: str) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text(pyproject)
    accredit.pin_clauz3(path, "clauz3==0.3.1")
    uv = tomlkit.parse(path.read_text())["tool"]["uv"]
    assert "clauz3" not in uv.get("sources", {})
    overrides = list(uv["override-dependencies"])
    assert overrides[-1] == "clauz3==0.3.1"
    assert [o for o in overrides if o.startswith("clauz3")] == ["clauz3==0.3.1"]


def test_find_cases_ignores_helpers(tmp_path: Path) -> None:
    for name in ["a_pass.py", "sub/b_fail.py", "helpers.py", "notes_pass.txt"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    assert [p.relative_to(tmp_path).as_posix() for p in accredit.find_cases(tmp_path)] == [
        "a_pass.py",
        "sub/b_fail.py",
    ]


def test_installed_metadata_reads_manifests(tmp_path: Path) -> None:
    tools = tmp_path / ".clauz3" / "cz3tools"
    with_manifest = tools / "finance" / "ynab"
    legacy = tools / "email"
    for domain in (with_manifest, legacy):
        (domain / "trusted").mkdir(parents=True)
        (domain / "trusted" / "effects.py").write_text("")
    (with_manifest / "clauz3.yaml").write_text(
        "name: finance/ynab\nrequirements:\n  python: ['typer>=0.12']\n"
    )
    src = tmp_path / "src"
    for own in ("finance/ynab", "email"):
        (src / "cz3tools" / own).mkdir(parents=True)
    dependency = tools / "filesystem"
    (dependency / "trusted").mkdir(parents=True)
    (dependency / "trusted" / "effects.py").write_text("")
    (dependency / "clauz3.yaml").write_text(
        "name: filesystem\nrequirements:\n  python: ['dep>=1']\n"
    )
    domains, python, manifest = accredit.installed_metadata(tmp_path, src)
    assert domains == ["email", "finance/ynab"]
    assert python == ["dep>=1", "typer>=0.12"]
    assert manifest == "legacy"


def test_sandbox_env_drops_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(accredit.TOKEN_ENV, "secret")
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("YNAB_TOKEN", "secret")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", str(tmp_path / "pythons"))
    env = accredit.sandbox_env(tmp_path / "home")
    assert "secret" not in env.values()
    assert env["HOME"] == str(tmp_path / "home")
    assert env["UV_CACHE_DIR"] == str(tmp_path / "cache")


def test_credentials_required_entry_is_not_run() -> None:
    entry = {
        "name": "x",
        "source": "gh:org/x",
        "ref": "abc",
        "visibility": "private",
        "clauz3": "0.3.1",
        "requires_credentials": ["SERVICE_TOKEN"],
    }
    domains, record = accredit.accredit(entry)
    assert domains is None
    assert record["status"] == "credentials-required"
    assert "SERVICE_TOKEN" in record["detail"]
