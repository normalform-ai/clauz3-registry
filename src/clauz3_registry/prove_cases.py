"""Prove proof cases and print one JSON line per case.

Run by the accreditation runner with the interpreter of the fresh project
that has the pinned clauz3 and the installed library, never imported by the
registry package itself (clauz3 is not one of its dependencies)::

    python -I prove_cases.py < spec.json

where the spec is ``{"cases": [...], "tools": ".clauz3/cz3tools", "import_roots": [...]}``.
Every trusted package under ``tools`` is a trusted root, found by clauz3's
own discovery rule (``trusted_dirs``), so the library's and its installed
dependencies' layers are all available, as in a project.

For each case it prints ``{"case", "outcome", "detail"}`` where ``outcome`` is

- ``proved``: every theorem concluded ``proved!``;
- ``failed``: the prover refuted an obligation (``detail`` names it);
- ``refused``: clauz3 refused the case statically (a configuration error,
  such as a disallowed import), before any proof;
- ``no-theorem``: the case declares nothing to prove.

The same exceptions ``clauz3 prove`` reports as configuration errors count as
refusals; anything else is a crash and propagates.
"""

import json
import sys
from pathlib import Path

from clauz3._vendor.deal_solver import Conclusion
from clauz3.libraries.layout import LayoutError, trusted_dirs
from clauz3.prover import ProverConfigError, prove_path


def outcome(case: Path, trusted: list[Path], imports: list[Path]) -> dict[str, str]:
    try:
        results = prove_path(case, trusted_roots=trusted, import_roots=imports)
    except (ProverConfigError, LayoutError, SyntaxError) as exc:
        return {"case": str(case), "outcome": "refused", "detail": str(exc)}
    if not results:
        return {"case": str(case), "outcome": "no-theorem", "detail": ""}
    bad = [r for r in results if r.proof.conclusion != Conclusion.OK]
    if not bad:
        return {"case": str(case), "outcome": "proved", "detail": ""}
    detail = "; ".join(f"{r.name}: {r.proof.conclusion.value} {r.proof}" for r in bad)
    return {"case": str(case), "outcome": "failed", "detail": detail}


def main() -> int:
    spec = json.loads(sys.stdin.read())
    trusted = trusted_dirs(Path(spec["tools"]))
    imports = [Path(root) for root in spec["import_roots"]]
    for case in spec["cases"]:
        print(json.dumps(outcome(Path(case), trusted, imports)))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
