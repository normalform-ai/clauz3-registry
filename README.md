# clauz3-registry

Registry of clauz3 trusted-layer libraries, with CI accreditation of each
pinned version.

[`registry.yaml`](registry.yaml) lists every library that can be installed
with `clauz3 install gh:org/repo`. Each entry pins one ref (a tag or full
commit sha) and carries an **accreditation record**: mechanical evidence,
produced by the runner in this repository, that the library's own proof cases
and tests pass at that ref against a stated clauz3.

The registry holds sources and evidence only. Titles, descriptions, setup
steps and dependencies stay in each library's `cz3tools/<domain>/clauz3.yaml`.
The `domains` list in an entry is read from those manifests when the entry is
accredited, never typed by hand.

## What accreditation means

An entry with `status: accredited` means that, on the stated date, the runner:

1. made a clean, shallow checkout of exactly `ref` (recorded as `commit`);
2. created a fresh uv project containing only the stated clauz3 (`clauz3`
   records the installed version, `prover` the Z3 and Python versions), and
   ran `clauz3 install` on the checkout, which installs the library and the
   dependencies its manifests declare;
3. proved every `*_pass.py` and `*_fail.py` under the entry's `cases`
   directory against the installed trusted layers (plus any test-only
   layers listed in `case_fixtures`, such as a mock second domain). Every pass case proved,
   and every fail case was refuted by the prover with a failed obligation (or,
   for a case listed in `expected_refusals`, was refused statically by
   clauz3). A fail case that is "rejected" because it would not import or
   because the prover crashed does not count;
4. ran the library's own test target (`just <test_recipe>` at the source
   root, with clauz3 overridden to the same version; or `clauz3 test` when
   the library has only a `tests/Justfile`), after any declared
   `test_setup` commands, and it passed within `test_timeout` seconds.

Steps 3 and 4 run with a throwaway `HOME` and none of the runner's
environment variables except `PATH` and locale settings, so no tokens or
stored credentials reach library code. Libraries must test against their own
mocks. An entry whose tests need credentials lists them in
`requires_credentials`; it is recorded as `credentials-required` and not run.

Accreditation does **not** mean:

- that the trusted code faithfully implements its effects. The proofs show
  that a program satisfies its contracts *given* the trusted layer's
  specifications; whether the effect bodies actually do what those
  specifications say is assumption A1 in the clauz3 paper, and this runner
  does not audit it;
- that the library's cases are sufficient, or that its contracts are the
  ones you want: only that its own cases conclude as their names say;
- anything about refs other than the pinned one, or clauz3 versions other
  than the stated one (the weekly job checks the latest release, see below);
- that a review of the code took place. Accreditation is not a badge granted
  by hand; it is what the runner observed.

`status: failed` records what went wrong in `detail` and lists any case that
concluded unexpectedly under `cases.unexpected`. A failed entry stays listed;
the status is the information.

## Running it locally

Needs [uv](https://docs.astral.sh/uv/), [just](https://just.systems) and git.
Private sources use your normal git credentials, or a token in
`CLAUZ3_REGISTRY_TOKEN`.

```bash
uv sync
just test                                  # lint, types, schema, pytest, doctests
uv run clauz3-registry list                # entries and their status
uv run clauz3-registry accredit clauz3-tools-home         # one entry; writes its record
uv run clauz3-registry accredit --all                     # every entry
uv run clauz3-registry accredit --all --clauz3 latest --no-write --report report.json
uv run clauz3-registry regressions report.json            # what would open an issue
```

`--keep DIR` keeps each entry's checkout, project and logs for debugging.
Records from a local run say `runner: local` and have no `run_url`.

## Adding or updating a library

1. The library must use the cz3tools layout: trusted code in
   `cz3tools/<domain>/trusted/{effects,contracts}.py`, a manifest in
   `cz3tools/<domain>/clauz3.yaml`, and proof cases named `*_pass.py` and
   `*_fail.py` (by default under `tests/cases/`). Its default test target
   must not contact real services.
2. Add an entry to `registry.yaml`:

   ```yaml
   - name: clauz3-tools-example         # the repository name
     source: gh:normalform-ai/clauz3-tools-example
     ref: 0123456789abcdef0123456789abcdef01234567   # tag or full sha
     visibility: private                # or public
     clauz3: 0.3.1                      # PyPI version, or git:<rev>
     # Optional:
     # cases: tests/cases               # where the *_pass.py / *_fail.py live
     # case_fixtures: [tests/fixtures]  # test-only layers the cases import (a mock domain)
     # test_recipe: test                # root justfile recipe; null for none
     # test_setup: ["uv run playwright install --with-deps chromium"]
     # test_timeout: 1800               # seconds before the test target is killed
     # expected_refusals: [bad_import_fail]
     # requires_credentials: [EXAMPLE_TOKEN]
   ```

   Do not write `domains` or `accreditation`; they are written by the runner.
   `just validate` checks the entry against the schema (see below).
3. Open a pull request. The **Accredit changed entries** workflow accredits
   every entry the pull request adds or changes and commits the records to
   the pull request's branch. On that bot commit, `ci.yml` runs again (in this
   repository a maintainer approves runs started by the bot) and the
   accreditation job skips itself, so the records commit never triggers
   another round.

## Schema

The schema's source of truth is the LinkML file
[`schema/registry.linkml.yaml`](schema/registry.linkml.yaml). The JSON Schema
[`src/clauz3_registry/registry.schema.json`](src/clauz3_registry/registry.schema.json)
is generated from it and committed, with the source's SHA-256 in its
`$comment`. Validation, here and in clauz3 core, uses only the committed JSON
Schema; LinkML is never imported on that path.

LinkML is needed only to regenerate. After editing the LinkML file, run
`just schema` (LinkML in an isolated `uv --with` environment) or install the
optional extra (`uv sync --extra linkml`). `just test`, and so CI, runs
`just schema-check`, which fails if the committed JSON Schema is stale.

## CI

| Workflow | When | What |
|---|---|---|
| `ci.yml` | every push and pull request | `just test` |
| `accredit-pr.yml` | pull requests that touch `registry.yaml` | accredit added or changed entries, commit the records |
| `weekly.yml` | Mondays, or by hand | accredit everything against the latest clauz3 release without rewriting records; open or comment on an issue for each entry that was accredited and now fails |
| `refresh.yml` | by hand | re-accredit everything at its pins and open a pull request with the records (as the registry App, so CI runs on it) |

### The token for private libraries

This repository is public, but most libraries are private, and the
workflow's own `GITHUB_TOKEN` can read only this repository. To accredit the
private libraries the workflows read a repository secret:

- **`CLAUZ3_REGISTRY_TOKEN`**: a fine-grained personal access token (or a
  GitHub App token) with **read-only Contents** access to the private
  `normalform-ai` library repositories.

When it is absent (including on pull requests from forks, which never receive
secrets), private entries are skipped with a notice in the run log and their
existing records are left as they are. Public entries still run. The token is
given to the runner process only; library code runs in a scrubbed environment
without it.

### The App that opens pull requests

`refresh.yml` pushes its branch and opens its pull request with a token minted
from a GitHub App, because a pull request opened with the workflow's own
`GITHUB_TOKEN` starts no `pull_request` workflows, so CI and accreditation
would never run on it. Without the App's secrets, the workflow stops at its
first step with an error naming the missing ones. Set it up once:

1. Create the App under the `normalform-ai` organization (Settings → Developer
   settings → GitHub Apps → New GitHub App). Give it any name and homepage,
   untick **Webhook → Active**, and grant exactly these **repository
   permissions**: **Contents: Read and write** and **Pull requests: Read and
   write** (Metadata: Read-only is added automatically). Leave every other
   permission at No access, and choose **Only on this account**.
2. On the App's page, note the **App ID** and generate a **private key** (a
   `.pem` file downloads).
3. Install the App (Install App → `normalform-ai`) with **Only select
   repositories** → `clauz3-registry`.
4. In this repository (Settings → Secrets and variables → Actions), add two
   repository secrets: **`REGISTRY_APP_ID`** with the App ID, and
   **`REGISTRY_APP_PRIVATE_KEY`** with the whole contents of the `.pem` file.

`weekly.yml` only opens or comments on issues, which need no CI, so it keeps
using `GITHUB_TOKEN`.

## Core integration

`clauz3 libraries` reads this registry's `registry.yaml` from `main` over
plain HTTPS (the repository is public, so no token is needed), caches it, and
shows each entry's accreditation status; `clauz3 install` and the Libraries
view use the cached copy. Without a network or a cache they fall back to the
built-in list. Listing reads the YAML only; it never clones or executes
library code. See `docs/registry.md` in normalform-ai/clauz3.
