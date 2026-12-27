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
npm dependencies using `make deps-audit` as a separate check on pull requests to
`main` (opened, reopened, updated, or marked ready for review). It also runs every
Sunday at 05:00 UTC (`0 5 * * 0`) and can be started manually from the GitHub Actions
tab using **Run workflow**. The first manual run can be made after the workflow
is merged into `main`.

For GitHub App setup for dependency update PRs, see the
[dependency audit guide](../tools/dependency_audit/README.md#github-app-for-update-prs).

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
