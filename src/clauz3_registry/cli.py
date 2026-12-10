"""``clauz3-registry``: validate the registry and accredit its entries."""

import datetime
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from clauz3_registry import registry
from clauz3_registry.accredit import (
    TOKEN_ENV,
    AccreditError,
    accredit,
    describe,
    run_url,
)

app = typer.Typer(help=__doc__, no_args_is_help=True, add_completion=False)

RegistryOption = Annotated[Path, typer.Option("--registry", help="Registry file.")]


@app.command()
def validate(path: RegistryOption = registry.REGISTRY) -> None:
    """Validate the registry against its JSON Schema."""
    data = registry.load(path)
    typer.echo(f"{path}: {len(data['libraries'])} entries, valid")


@app.command("list")
def list_entries(
    path: RegistryOption = registry.REGISTRY,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List entries with their pinned ref and accreditation status."""
    data = registry.load(path)
    if as_json:
        typer.echo(json.dumps(data["libraries"], indent=2))
        return
    for library in data["libraries"]:
        record = library.get("accreditation")
        status = describe(record) if record else "not yet accredited"
        typer.echo(f"{library['name']} ({library['visibility']}) @ {library['ref'][:12]}")
        typer.echo(f"  domains: {', '.join(library.get('domains', [])) or '-'}")
        typer.echo(f"  {status}")


def _failure(entry: registry.Entry, detail: str) -> dict[str, Any]:
    """Record for an entry whose checkout or installation failed."""
    runner, url = run_url()
    return {
        "status": "failed",
        "clauz3": entry["clauz3"],
        "date": datetime.date.today().isoformat(),
        "commit": entry["ref"],
        "runner": runner,
        "run_url": url,
        "detail": detail,
    }


@app.command("accredit")
def accredit_command(
    names: Annotated[list[str] | None, typer.Argument(help="Entry names.")] = None,
    all_entries: Annotated[bool, typer.Option("--all", help="Accredit every entry.")] = False,
    clauz3: Annotated[
        str | None,
        typer.Option(help="Override each entry's clauz3 pin; `latest` for the newest release."),
    ] = None,
    write: Annotated[
        bool, typer.Option(help="Write domains and records into the registry.")
    ] = True,
    report: Annotated[
        Path | None, typer.Option(help="Also write the results as JSON here.")
    ] = None,
    skip_private: Annotated[
        bool,
        typer.Option(help=f"Skip private entries (CI sets this when {TOKEN_ENV} is unset)."),
    ] = False,
    keep: Annotated[
        Path | None, typer.Option(help="Keep the work directories under this path.")
    ] = None,
    jobs: Annotated[int, typer.Option(min=1, help="Entries to accredit at once.")] = 1,
    path: RegistryOption = registry.REGISTRY,
) -> None:
    """Accredit entries: clean checkout, fresh install, proof cases, test target.

    Exits 0 once every selected entry has a record, whatever its status; the
    status is the result. A library failure is recorded as `failed`.
    """
    data = registry.load(path)
    if all_entries == bool(names):
        raise typer.BadParameter("give entry names or --all, not both or neither")
    selected = [entry["name"] for entry in data["libraries"]] if all_entries else names or []
    results: dict[str, Any] = {}
    runnable = []
    for name in selected:
        entry = registry.entry(data, name)
        if skip_private and entry["visibility"] == "private":
            typer.echo(
                f"::notice title=Skipped {name}::{name} is private and {TOKEN_ENV} "
                "is not set; add the secret to accredit it (see README)."
            )
            continue
        runnable.append(entry)

    def one(entry: registry.Entry) -> tuple[list[str] | None, dict[str, Any]]:
        work = keep / entry["name"] if keep else None
        try:
            return accredit(entry, clauz3=clauz3, keep=work, log=typer.echo)
        except AccreditError as exc:
            return entry.get("domains"), _failure(entry, str(exc))

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(one, entry): entry for entry in runnable}
        for future in as_completed(futures):
            entry, (domains, record) = futures[future], future.result()
            name = entry["name"]
            summary = describe(record) if "cases" in record else record["status"]
            typer.echo(f"[{name}] {summary}")
            if record.get("detail"):
                typer.echo(record["detail"])
            results[name] = {"domains": domains, "accreditation": record}
            if write:
                if domains is not None:
                    entry["domains"] = domains
                if not same_evidence(entry.get("accreditation"), record):
                    entry["accreditation"] = record
                registry.save(data, path)
    if report is not None:
        report.write_text(json.dumps(results, indent=2))


def same_evidence(old: dict[str, Any] | None, new: dict[str, Any]) -> bool:
    """Whether a CI record ``old`` already states what ``new`` found.

    Re-running an unchanged entry then leaves its record (and its run link)
    alone instead of rewriting only the date.

    >>> ci = {"status": "accredited", "runner": "ci", "date": "2026-12-01",
    ...       "run_url": "https://ci/1", "commit": "abc"}
    >>> same_evidence(ci, {**ci, "date": "2026-12-09", "run_url": "https://ci/2"})
    True
    >>> same_evidence(ci, {**ci, "status": "failed"})
    False
    >>> same_evidence({**ci, "runner": "local"}, ci)
    False
    """
    if old is None or old.get("runner") != "ci" or new.get("runner") != "ci":
        return False
    volatile = {"date", "run_url"}
    return {k: v for k, v in old.items() if k not in volatile} == {
        k: v for k, v in new.items() if k not in volatile
    }


@app.command()
def changed(
    base: Annotated[Path, typer.Argument(help="The registry file on the base branch.")],
    path: RegistryOption = registry.REGISTRY,
) -> None:
    """Print the names of entries added or changed relative to BASE, one per line."""
    before = yaml.safe_load(base.read_text()) if base.stat().st_size else {"libraries": []}
    for name in registry.changed_entries(before, registry.load(path)):
        typer.echo(name)


def regression_lines(data: registry.Registry, results: dict[str, Any]) -> list[str]:
    """Markdown lines for entries accredited in the registry that now fail.

    >>> data = {"libraries": [{"name": "a", "accreditation": {"status": "accredited",
    ...     "clauz3": "0.3.0"}}, {"name": "b", "accreditation": {"status": "failed"}}]}
    >>> results = {"a": {"accreditation": {"status": "failed", "clauz3": "0.4.0",
    ...     "detail": "1 case(s) did not conclude as expected"}},
    ...     "b": {"accreditation": {"status": "failed", "clauz3": "0.4.0"}}}
    >>> for line in regression_lines(data, results):
    ...     print(line)
    - **a**: accredited against clauz3 0.3.0, failed against 0.4.0: 1 case(s) did not ...
    """
    lines = []
    for name, result in results.items():
        before = registry.entry(data, name).get("accreditation") or {}
        now = result["accreditation"]
        if before.get("status") == "accredited" and now["status"] == "failed":
            reason = now.get("detail", "").splitlines()[0] if now.get("detail") else ""
            lines.append(
                f"- **{name}**: accredited against clauz3 {before['clauz3']}, "
                f"failed against {now['clauz3']}: {reason}"
            )
    return lines


@app.command()
def regressions(
    report: Annotated[Path, typer.Argument(help="JSON written by `accredit --report`.")],
    path: RegistryOption = registry.REGISTRY,
    output: Annotated[Path | None, typer.Option(help="Write the Markdown issue body here.")] = None,
) -> None:
    """Report entries that were accredited but fail in REPORT; exit 1 if any do."""
    results = json.loads(report.read_text())
    lines = regression_lines(registry.load(path), results)
    if not lines:
        typer.echo("no regressions")
        return
    body = "\n".join(
        [
            "Weekly re-accreditation against the latest clauz3 found regressions:",
            "",
            *lines,
            "",
            f"Run: {run_url()[1] or 'local'}",
        ]
    )
    typer.echo(body)
    if output is not None:
        output.write_text(body + "\n")
    raise typer.Exit(1)
