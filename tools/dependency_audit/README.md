# Dependency audit

Run the registered checks from the repository root:

```sh
make deps-audit
python tools/dependency_audit/src/check_deps.py
```

The runner prints a summary and exits nonzero if any check fails. Only npm is
registered. To add another check, register its script in `CHECKS` in
`src/check_deps.py` and provide its toolchain in the workflow.

## npm check

Reports vulnerabilities and dependency update suggestions for npm projects
in the repository. Only directories containing both `package.json` and
`package-lock.json` are checked.

From the repository root, with Node.js and npm installed:

```sh
python tools/dependency_audit/src/check_npm.py
python tools/dependency_audit/src/check_npm.py --audit-level high
```

The script runs `npm audit` and `npm outdated` in each project. By default,
moderate or higher severity findings make it exit nonzero; `--audit-level`
changes the threshold (`info`, `low`, `moderate`, `high`, or
`critical`). Update suggestions are informational and do not modify
dependencies or lockfiles.

The repository's `make deps-audit` target invokes this check through the runner.
Review package updates in the affected npm module and run its tests before
committing; avoid automatically applying breaking updates.

The [Dependency audit workflow](../../.github/workflows/dependency-audit.yml)
runs on PRs to `main`, on manual dispatch, and Sundays at 05:00 UTC. Keep
the existing **dependencies** and **Code quality** PR checks. PR and
manual runs fail on blocking findings. Technical failures fail every run.

A scheduled run on `main` uses that run's audit findings to prepare one PR
from `dependencies/automated-update` when npm can propose targeted updates.
If a PR from that branch is already open, the run reports its URL and skips
preparation. The PR lists actual locked version changes, major updates,
advisories, and blocking findings that need manual review. The existing PR
checks verify the changes. If publication fails after branch creation,
inspect that branch before removing it for a later retry.

## GitHub App for update PRs

Install the dependency GitHub App on this repository with **Contents** and
**Pull requests** read and write permissions. Set the Actions repository
variable `DEPENDENCY_APP_CLIENT_ID` to its Client ID and the secret
`DEPENDENCY_APP_PRIVATE_KEY` to its PEM private key. Only the publication step
uses the installation token, which allows the normal PR checks to run.
