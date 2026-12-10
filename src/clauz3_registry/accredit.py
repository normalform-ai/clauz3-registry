"""Accredit one registry entry: check out its pinned ref and run its own checks.

The steps, each in a fresh temporary directory:

1. Clean checkout of ``source`` at ``ref`` (a shallow fetch of exactly that
   tag or sha), recording the commit it resolves to.
2. A fresh uv project with only the pinned clauz3, into which
   ``clauz3 install <checkout>`` installs the library and its declared
   dependencies. Domains are read from the installed manifests.
3. Every ``*_pass.py`` and ``*_fail.py`` under the entry's cases directory is
   proved against the installed trusted layers (plus any test-only layers
   named in ``case_fixtures``). A pass case must prove; a fail
   case must be refuted by the prover (a failed obligation), or, when listed in
   ``expected_refusals``, refused statically by clauz3.
4. The library's own test target (``just <test_recipe>`` at the source root)
   runs in the checkout with clauz3 overridden to the pinned version. A
   library with no root justfile runs its ``tests/Justfile`` through
   ``clauz3 test``.

Steps 3 and 4 run with a scrubbed environment: a throwaway ``HOME`` and no
inherited tokens or credentials, so a library can only pass by testing against
its own mocks. An entry that declares ``requires_credentials`` is recorded as
``credentials-required`` and not run.
"""

import base64
import datetime
import json
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

import tomlkit
import yaml

from clauz3_registry.registry import Entry

CLAUZ3_GIT = "https://github.com/normalform-ai/clauz3"
#: Environment variable holding a token with read access to private sources.
TOKEN_ENV = "CLAUZ3_REGISTRY_TOKEN"  # noqa: S105 - a variable name
#: Variables passed through to library code; everything else is dropped.
PASSTHROUGH = ("PATH", "LANG", "LC_ALL", "TERM", "TMPDIR", "SSL_CERT_FILE")
PYTHON = "3.12"
TAIL = 4000
#: Seconds the test target may run before it is killed and counts as failed.
TEST_TIMEOUT = 1800
#: Lines of a failing test target's output kept in the record.
DETAIL_LINES = 15


class AccreditError(RuntimeError):
    """A step outside the library's own checks failed (checkout, install)."""


@dataclass(frozen=True)
class CaseResult:
    case: str
    expected: str
    got: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.expected == self.got


def clauz3_requirement(pin: str) -> str:
    """The pip requirement for a registry clauz3 pin.

    >>> clauz3_requirement("0.3.1")
    'clauz3==0.3.1'
    >>> clauz3_requirement("git:1202941")
    'clauz3 @ git+https://github.com/normalform-ai/clauz3@1202941'
    >>> clauz3_requirement("latest")
    'clauz3'
    """
    if pin == "latest":
        return "clauz3"
    if pin.startswith("git:"):
        return f"clauz3 @ git+{CLAUZ3_GIT}@{pin.removeprefix('git:')}"
    return f"clauz3=={pin}"


def source_url(source: str) -> str:
    """HTTPS clone URL for a ``gh:org/repo`` source.

    >>> source_url("gh:normalform-ai/clauz3-tools-home")
    'https://github.com/normalform-ai/clauz3-tools-home.git'
    """
    return f"https://github.com/{source.removeprefix('gh:')}.git"


def expected_outcome(case: Path, refusals: list[str]) -> str:
    """What a case must conclude, from its name.

    >>> expected_outcome(Path("cases/no_emails_pass.py"), [])
    'proved'
    >>> expected_outcome(Path("cases/no_emails_fail.py"), [])
    'failed'
    >>> expected_outcome(Path("cases/bad_import_fail.py"), ["bad_import_fail"])
    'refused'
    """
    if case.name.endswith("_pass.py"):
        return "proved"
    return "refused" if case.stem in refusals else "failed"


def find_cases(root: Path) -> list[Path]:
    """Every ``*_pass.py`` and ``*_fail.py`` below ``root``, sorted."""
    return sorted(
        path for path in root.rglob("*.py") if path.name.endswith(("_pass.py", "_fail.py"))
    )


def run(
    args: list[str], *, cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command, capturing its output, without raising on failure."""
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def run_merged(
    args: list[str], *, cwd: Path, env: dict[str, str], timeout: int = TEST_TIMEOUT
) -> tuple[bool, str]:
    """Run a test command; return whether it passed and its interleaved output.

    The command runs in its own process group, which is killed entirely
    (browsers and servers it started included) if it outlives ``timeout``.

    >>> run_merged(["sh", "-c", "echo out; echo err >&2"], cwd=Path("."), env={})
    (True, 'out\\nerr\\n')
    >>> run_merged(["sleep", "5"], cwd=Path("."), env={}, timeout=1)
    (False, '\\ntimed out after 1 s; the process group was killed')
    """
    with subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            note = f"\ntimed out after {timeout} s; the process group was killed"
            return False, (output + note)[-TAIL:]
    return process.returncode == 0, output[-TAIL:]


def must(
    args: list[str], *, cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a setup command; a failure is an :class:`AccreditError`."""
    done = run(args, cwd=cwd, env=env)
    if done.returncode != 0:
        output = (done.stdout + done.stderr)[-TAIL:]
        raise AccreditError(f"`{' '.join(args)}` failed:\n{output}")
    return done


def checkout(source: str, ref: str, dest: Path, token: str | None) -> str:
    """Shallow-fetch ``ref`` of ``source`` into ``dest``; return the commit sha.

    A token is sent as an HTTP header, as actions/checkout does, so it never
    appears in the remote URL or in the checkout's git config.
    """
    dest.mkdir(parents=True)
    must(["git", "init", "-q"], cwd=dest)
    auth: list[str] = []
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        auth = [
            "-c",
            f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}",
        ]
    url = source_url(source)
    must(["git", *auth, "fetch", "-q", "--depth", "1", url, ref], cwd=dest)
    must(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], cwd=dest)
    return must(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()


def sandbox_env(home: Path) -> dict[str, str]:
    """Environment for library code: a throwaway HOME and no inherited secrets.

    uv's cache and managed Pythons keep their real locations so runs stay fast.
    """
    home.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in PASSTHROUGH if key in os.environ}
    uv_dirs = {
        "UV_CACHE_DIR": ["uv", "cache", "dir"],
        "UV_PYTHON_INSTALL_DIR": ["uv", "python", "dir"],
    }
    for key, command in uv_dirs.items():
        env[key] = os.environ.get(key) or must(command, cwd=home).stdout.strip()
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local/share"),
        XDG_CACHE_HOME=str(home / ".cache"),
        GIT_TERMINAL_PROMPT="0",
        UV_NO_PROGRESS="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return env


def fresh_project(project: Path, requirement: str, env: dict[str, str]) -> None:
    """A new uv project whose only dependency is clauz3."""
    project.mkdir(parents=True)
    must(
        ["uv", "init", "-q", "--bare", "--no-workspace", "--python", PYTHON],
        cwd=project,
        env=env,
    )
    # --bare writes no .python-version; pin it so every run uses PYTHON.
    must(["uv", "python", "pin", "-q", PYTHON], cwd=project, env=env)
    must(["uv", "add", "-q", requirement], cwd=project, env=env)


def installed_domains(tools: Path) -> list[Path]:
    """Installed domain directories: those holding a ``trusted`` package.

    >>> import tempfile
    >>> tools = Path(tempfile.mkdtemp())
    >>> for d in ["a/core/trusted", "a/core/trusted/sub/trusted", "b/trusted", "c"]:
    ...     (tools / d).mkdir(parents=True)
    ...     _ = (tools / d / "x.py").write_text("")
    >>> [d.relative_to(tools).as_posix() for d in installed_domains(tools)]
    ['a/core', 'b']
    """
    found: list[Path] = []
    for trusted in sorted(tools.rglob("trusted")):
        if not any(trusted.glob("*.py")):
            continue
        if any(trusted.is_relative_to(d / "trusted") for d in found):
            continue
        found.append(trusted.parent)
    return found


def installed_metadata(project: Path, src: Path) -> tuple[list[str], list[str], str]:
    """Domains, Python requirements and manifest status of installed layers.

    Domains are those the library at ``src`` provides itself, not the
    dependencies installed beside it; Python requirements cover both. A
    domain's name comes from its ``clauz3.yaml`` when there is one, else from
    its path under ``.clauz3/cz3tools``.
    """
    tools = project / ".clauz3" / "cz3tools"
    domains: list[str] = []
    python: list[str] = []
    legacy = False
    for domain in installed_domains(tools):
        relative = domain.relative_to(tools)
        own = (src / "cz3tools" / relative).is_dir()
        manifest = domain / "clauz3.yaml"
        if manifest.is_file():
            data = yaml.safe_load(manifest.read_text())
            python += data.get("requirements", {}).get("python", [])
            if own:
                domains.append(data["name"])
        elif own:
            legacy = True
            domains.append(domain.relative_to(tools).as_posix())
    return domains, sorted(set(python)), "legacy" if legacy else "present"


def prove(
    project: Path, cases: list[Path], refusals: list[str], env: dict[str, str]
) -> list[CaseResult]:
    """Prove ``cases`` in ``project`` with the helper, one JSON line per case."""
    spec = {
        "cases": [str(case) for case in cases],
        "tools": str(project / ".clauz3" / "cz3tools"),
        "import_roots": [str(project / ".clauz3")],
    }
    helper = files("clauz3_registry") / "prove_cases.py"
    with as_file(helper) as script:
        done = subprocess.run(
            ["uv", "run", "-q", "--no-sync", "python", "-I", str(script)],
            cwd=project,
            env=env,
            input=json.dumps(spec),
            capture_output=True,
            text=True,
            check=False,
        )
    lines = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    if done.returncode != 0 or len(lines) != len(cases):
        output = (done.stdout + done.stderr)[-TAIL:]
        raise AccreditError(f"the case prover crashed:\n{output}")
    return [
        CaseResult(
            case=Path(line["case"]).name.removesuffix(".py"),
            expected=expected_outcome(Path(line["case"]), refusals),
            got=line["outcome"],
            detail=line["detail"],
        )
        for line in lines
    ]


def pin_clauz3(pyproject: Path, requirement: str) -> None:
    """Make a checkout's project resolve clauz3 to ``requirement``.

    Drops any ``[tool.uv.sources]`` override for clauz3 (a git rev or a sibling
    path) and adds ``requirement`` to ``override-dependencies``, which also
    replaces a direct ``clauz3 @ git+...`` dependency.
    """
    doc = tomlkit.parse(pyproject.read_text())
    tool = doc.setdefault("tool", tomlkit.table())
    uv = tool.setdefault("uv", tomlkit.table())
    sources = uv.get("sources")
    if sources is not None and "clauz3" in sources:
        del sources["clauz3"]
    overrides = [d for d in uv.get("override-dependencies", []) if not d.startswith("clauz3")]
    uv["override-dependencies"] = [*overrides, requirement]
    pyproject.write_text(tomlkit.dumps(doc))


def just_recipes(directory: Path) -> list[str]:
    """Recipe names of the justfile in ``directory`` (none if there is none)."""
    names = {"justfile", "Justfile", ".justfile"}
    if not any((directory / name).is_file() for name in names):
        return []
    return must(["just", "--summary"], cwd=directory).stdout.split()


def run_test_target(
    entry: Entry, src: Path, project: Path, requirement: str, env: dict[str, str]
) -> tuple[str | None, bool | None, str]:
    """Run the library's test target; return (command, passed, output tail)."""
    recipe = entry.get("test_recipe", "test")
    if recipe is None:
        return None, None, ""
    timeout = entry.get("test_timeout", TEST_TIMEOUT)
    if (src / "pyproject.toml").is_file():
        pin_clauz3(src / "pyproject.toml", requirement)
    for setup in entry.get("test_setup", []):
        ok, output = run_merged(shlex.split(setup), cwd=src, env=env)
        if not ok:
            return setup, False, output
    if recipe in just_recipes(src):
        command = ["just", recipe]
        passed, output = run_merged(command, cwd=src, env=env, timeout=timeout)
    elif (src / "tests" / "Justfile").is_file():
        command = ["clauz3", "test", str(src)]
        passed, output = run_merged(
            ["uv", "run", "-q", "--no-sync", *command], cwd=project, env=env, timeout=timeout
        )
        command = ["clauz3", "test", "."]
    else:
        return None, None, ""
    return " ".join(command), passed, output


def versions(project: Path, env: dict[str, str]) -> dict[str, str]:
    """clauz3, Z3 and Python versions installed in ``project``."""
    code = (
        "import importlib.metadata as m, json, platform, z3; "
        "print(json.dumps({'clauz3': m.version('clauz3'), "
        "'z3': z3.get_version_string(), 'python': platform.python_version()}))"
    )
    done = must(["uv", "run", "-q", "--no-sync", "python", "-c", code], cwd=project, env=env)
    return dict(json.loads(done.stdout))


def run_url() -> tuple[str, str | None]:
    """Whether this is a CI run, and the link to it."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        server = os.environ["GITHUB_SERVER_URL"]
        repo = os.environ["GITHUB_REPOSITORY"]
        return "ci", f"{server}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    return "local", None


def credentials_record(entry: Entry, today: str) -> dict[str, Any]:
    runner, url = run_url()
    return {
        "status": "credentials-required",
        "clauz3": entry["clauz3"],
        "date": today,
        "commit": entry["ref"],
        "runner": runner,
        "run_url": url,
        "detail": "tests need " + ", ".join(entry["requires_credentials"]) + "; not run",
    }


def accredit(
    entry: Entry,
    *,
    clauz3: str | None = None,
    keep: Path | None = None,
    log: Callable[[str], None] = print,
) -> tuple[list[str] | None, dict[str, Any]]:
    """Accredit ``entry``; return its domains and its accreditation record.

    ``clauz3`` overrides the entry's pin (``latest`` for the newest release).
    ``keep`` keeps the work directory there instead of deleting it.
    """
    today = datetime.date.today().isoformat()
    if entry.get("requires_credentials"):
        return entry.get("domains"), credentials_record(entry, today)
    requirement = clauz3_requirement(clauz3 or entry["clauz3"])
    if keep is None:
        work = Path(tempfile.mkdtemp(prefix=f"accredit-{entry['name']}-"))
    else:
        work = keep
        work.mkdir(parents=True, exist_ok=True)
    src, project = work / "src", work / "project"
    env = sandbox_env(work / "home")
    log(f"[{entry['name']}] checkout {entry['source']}@{entry['ref']}")
    commit = checkout(entry["source"], entry["ref"], src, os.environ.get(TOKEN_ENV))
    log(f"[{entry['name']}] fresh project with {requirement}")
    fresh_project(project, requirement, env)
    found = versions(project, env)
    # Test the test target against exactly the clauz3 the project resolved.
    requirement = f"clauz3=={found['clauz3']}" if "@" not in requirement else requirement
    must(
        ["uv", "run", "-q", "--no-sync", "clauz3", "install", str(src)],
        cwd=project,
        env=env,
    )
    domains, python, manifest = installed_metadata(project, src)
    for fixture in entry.get("case_fixtures", []):
        must(
            ["uv", "run", "-q", "--no-sync", "clauz3", "install", str(src / fixture)],
            cwd=project,
            env=env,
        )
    if python:
        must(["uv", "add", "-q", *python], cwd=project, env=env)
    cases = find_cases(src / entry.get("cases", "tests/cases"))
    log(f"[{entry['name']}] proving {len(cases)} cases")
    results = prove(project, cases, entry.get("expected_refusals", []), env)
    log(f"[{entry['name']}] running the test target")
    command, passed, output = run_test_target(entry, src, project, requirement, env)
    passes = [r for r in results if r.expected == "proved"]
    fails = [r for r in results if r.expected != "proved"]
    unexpected = [r for r in results if not r.ok]
    problems = []
    if not results:
        problems.append(f"no proof cases under {entry.get('cases', 'tests/cases')}")
    if unexpected:
        problems.append(f"{len(unexpected)} case(s) did not conclude as expected")
    if passed is False:
        tail = "\n".join(output.strip().splitlines()[-DETAIL_LINES:])
        problems.append(f"`{command}` failed; last lines:\n{tail}")
    runner, url = run_url()
    record: dict[str, Any] = {
        "status": "failed" if problems else "accredited",
        "clauz3": found["clauz3"],
        "date": today,
        "commit": commit,
        "runner": runner,
        "run_url": url,
        "prover": {"z3": found["z3"], "python": found["python"]},
        "manifest": manifest,
        "cases": {
            "pass": {"total": len(passes), "as_expected": sum(r.ok for r in passes)},
            "fail": {"total": len(fails), "as_expected": sum(r.ok for r in fails)},
            "unexpected": [
                {
                    "case": r.case,
                    "expected": r.expected,
                    "got": f"{r.got} {r.detail}".strip(),
                }
                for r in unexpected
            ],
        },
        "tests": {
            "command": command,
            "result": "none" if passed is None else ("passed" if passed else "failed"),
        },
    }
    if problems:
        # Paths inside the throwaway work directory mean nothing in a record.
        record["detail"] = "\n".join(problems).replace(f"{work}/", "")
    for item in record["cases"]["unexpected"]:
        item["got"] = item["got"].replace(f"{work}/", "")
    if keep is None:
        shutil.rmtree(work)
    return domains, record


def describe(record: dict[str, Any]) -> str:
    """One-line summary of an accreditation record.

    >>> describe({"status": "accredited", "clauz3": "0.3.1", "date": "2026-12-09",
    ...           "cases": {"pass": {"total": 3, "as_expected": 3},
    ...                     "fail": {"total": 2, "as_expected": 2}},
    ...           "tests": {"result": "passed"}})
    'accredited against clauz3 0.3.1 on 2026-12-09 (pass 3/3, fail 2/2, tests passed)'
    """
    if record["status"] == "credentials-required":
        return f"credentials required, not run ({record['date']})"
    cases = record["cases"]
    counts = ", ".join(
        f"{kind} {cases[kind]['as_expected']}/{cases[kind]['total']}" for kind in ("pass", "fail")
    )
    return (
        f"{record['status']} against clauz3 {record['clauz3']} on {record['date']} "
        f"({counts}, tests {record['tests']['result']})"
    )
