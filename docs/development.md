# Development

Use the repository's existing QA tooling instead of adding parallel formatting
or linting workflows.

## Repository QA

The three public QA commands are:

```shell
make qa-check
make qa-format shared argocd code-qa publisher
make qa-secrets
```

`qa-check` runs each selected module's checks and tests without changing
source files. `qa-format` first fixes supported formatting problems, then
reruns checks and tests. Both scan repository secrets by default. `qa-secrets`
runs only the repository-wide TruffleHog scan. All three finish with
`=== QA: PASSED ===` or `=== QA: FAILED ===`.

Select modules positionally, or pass `MODULE=demo` in CI. Run without
module selectors to cover the whole repository. The `code-qa` module is
the QA engine itself, not a command.

Install Python, Git, and Node.js with npm. The QA runner uses
`.local/qa-runtime` for pinned local dependencies. Infrastructure checks
bootstrap OpenTofu and TFLint with local caches; no AWS state or credentials
are needed for offline validation. See the [QA guide](../tools/code_qa/README.md)
for module configuration and scoped formatting.

CI uses the module registry to run `qa-check` in parallel, with a separate
`make qa-secrets` job. Git hooks use an internal adapter for lighter,
changed-file-only code checks; pre-push invokes the `qa-secrets` CLI
with its changed-file scope. These hooks do not invoke whole-module tests.

## Dependency checks

Run dependency checks and collect all results:

```shell
make deps-audit
python tools/dependency_audit/src/check_deps.py
```

The runner executes every registered check even if an earlier check fails or
cannot start, then prints a summary. It exits nonzero if any check fails.
Currently only npm is registered; Java, Python, and Go audits are not yet
implemented. The npm check fails on audit findings at `moderate` severity or
above. Outdated packages are printed as update suggestions only.

The [Dependency audit workflow](../.github/workflows/dependency-audit.yml) checks
npm dependencies on pull requests to `main` (opened, reopened, updated, or marked
ready for review), every Sunday at 05:00 UTC (`0 5 * * 0`), and on manual dispatch.
It has three jobs:

- **Audit dependencies** runs each registered ecosystem check once, saves the
  versioned JSON report as `dependency-audit-report`, and exposes status, audited
  commit, and actionable-finding outputs. Findings do not fail this job;
  technical errors do.
- **Prepare dependency update PR** consumes that report only on scheduled runs
  on the default branch (`main`) with actionable blocking vulnerabilities.
  It prepares one combined PR from `dependencies/automated-update` to `main`,
  using the dependency GitHub App. It checks the audited baseline is current
  and safely reuses or updates the existing PR without force-pushing. Human
  branch commits or edits inside generated PR text require manual intervention.
- **Dependency audit result** runs after success, failure, or skipped preparation
  unless cancelled. It applies the trigger-specific policy and publishes warning
  annotations and a Markdown summary with unresolved findings and the PR URL.

PR and manual runs are read-only: blocking vulnerabilities or technical audit
errors fail the final check; lower-severity findings and optional updates are
informational. Scheduled runs succeed when necessary updates are prepared in a
new or existing PR, or when findings have no available fix (with warnings).
An actionable update that cannot be prepared/published, including unexpectedly
skipped preparation, fails. Major updates require review; the automation does
not change application source or claim fixes before PR checks confirm them.
Automatic update branches receive the same Dependency audit and Code quality
PR checks as other branches.

In repository branch protection or rulesets, manually require **Dependency audit
result** after its first run, replacing any old dependency-audit job requirement.
Keep the existing Code quality requirement. Do not require the scheduled-only
preparation job or the findings-tolerant audit job as the dependency gate.
This configuration is not changed automatically by the workflow.

For GitHub App setup for dependency update PRs, see the
[dependency audit guide](../tools/dependency_audit/README.md#github-app-for-update-prs).
That guide also documents the report schema, branch reuse restrictions, and
registration of future ecosystem audit and remediation adapters.

Python audit tools use explicit CLI parameters and JSON results independently
of CI. The workflow passes repository/bot identity, operation statuses, and a
`check` (PR/manual) or `maintenance` (scheduled) result policy. Only the workflow
reads Actions context, configures authentication and package manager credentials,
and publishes job outputs, annotations, and step summaries. See the
[portable CLI interface](../tools/dependency_audit/README.md#portable-command-interface).

## Git hooks

Git hooks are managed through `prek`; the QA implementation itself lives under
`tools/code_qa`.

Install local hook tooling:

```shell
python tools/git_hooks/src/setup_prek.py
python tools/git_hooks/src/setup_git_hooks.py --mode lint-only
```

Available pre-commit modes:

- `lint-only`: check-only, no file edits.
- `format-and-lint`: format, then lint; the commit fails if files were changed
  by the hook.

Selected mode is stored in local git config key `hooks.qaMode`. Both pre-commit
and pre-push hooks are installed from `prek.toml`.

If `python` is unavailable in PATH on Windows, use `py -3` instead.
