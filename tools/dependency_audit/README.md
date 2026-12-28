# Dependency audit

Run all registered dependency checks from the repository root:

```sh
make deps-audit
python tools/dependency_audit/src/check_deps.py
```

The runner executes every registered check in a separate Python process,
preserves its human-readable output, and prints a final summary. Currently
only npm is registered; Maven, Go, Python, and other integrations are not
implemented. Local commands exit zero with no blocking findings, 1 with
blocking findings, and 2 on technical execution errors. The default blocking
severity is `moderate`; lower-severity findings and outdated dependencies are
informational. `--audit-level info|low|moderate|high|critical` changes the threshold.

## npm check

Only modules with both `package.json` and `package-lock.json` are audited.
Generated, local, and dependency directories are excluded. Lockfile v2/v3 is
required so actual versions and dependency locations can be read reliably.

```sh
python tools/dependency_audit/src/check_npm.py
python tools/dependency_audit/src/check_npm.py --audit-level high
```

Each module runs `npm audit --json --package-lock-only` and `npm outdated --json`
once. Audited versions come from the lockfile; outdated suggestions use npm's
installed tree. Run `npm ci --ignore-scripts --no-audit --no-fund` in a fresh
module first for complete outdated results. The workflow explicitly passes
`--prepare-environment`, which performs that installation before the two checks.
Local commands do not install anything unless this option is requested.
Lifecycle scripts and installation's automatic audit are disabled. The same
responses supply both human-readable and structured output, without updating
manifests or lockfiles.

Missing/invalid JSON, incomplete advisory data, inconsistent vulnerability
totals, unknown severity, unavailable lockfile versions/locations, and command
errors are technical failures. An empty or partial response never means a clean
security audit. An empty outdated object is valid only with a successful exit.

## Structured report

Both scripts accept `--report PATH` to write JSON. The workflow explicitly uses
reporting mode:

```sh
python tools/dependency_audit/src/check_deps.py --reporting --prepare-environment --report /tmp/audit/report.json
```

`--reporting` exits zero for both clean audits and completed audits with findings;
technical errors still exit 2. It does not change the default local CLI policy.
No second audit is performed to generate the report.

The version 1 report has these fields:

| Field            | Meaning                                                                                                 |
| ---------------- | ------------------------------------------------------------------------------------------------------- |
| `schema_version` | Contract version, currently `1`.                                                                        |
| `commit`         | Full audited Git commit SHA.                                                                            |
| `audit_level`    | Blocking severity threshold.                                                                            |
| `status`         | `clean` (no blocking findings), `findings` (blocking findings), or `error` (technical execution error). |
| `actionable`     | Whether a blocking finding has remediation information. This does not override an `error` status.       |
| `modules`        | Ecosystem/module results; partial results survive errors.                                               |
| `errors`         | Technical errors with ecosystem, module, and operation context.                                         |

Each module contains `ecosystem`, repository-relative `path`, `dependencies`,
`findings`, and `updates`. `dependencies` records actual locked `package`,
`version`, `location`, and `type` (`direct` or `transitive`). Multiple installed
copies retain their locations and versions.

A finding contains `package`, installed `versions`, `type`, `severity`,
`advisories` (`title`, `id`, `url`, where available), `related` package names
for inherited npm advisories, and `remediation`. For example:

```json
{
  "package": "example",
  "versions": ["1.0.0"],
  "type": "direct",
  "severity": "high",
  "advisories": [
    {
      "title": "Example advisory",
      "id": "GHSA-example",
      "url": "https://github.com/advisories/GHSA-example"
    }
  ],
  "related": [],
  "remediation": {
    "package": "example",
    "target": "2.0.0",
    "major": true,
    "strategy": "explicit"
  }
}
```

`remediation: null` means npm reports no available fix. An explicit remediation
can name a direct parent package that must change to address a transitive issue.
For npm's boolean `fixAvailable: true`, `target` is null and `strategy` is
`within-range`: a targeted `npm update PACKAGE` resolves concrete versions
within the existing constraints. Explicit targets use targeted `npm install
PACKAGE@VERSION --save-exact`. Both operations use `--package-lock-only`,
`--ignore-scripts`, `--no-audit`, and `--no-fund`. No blanket `npm audit fix`,
`--force`, or optional-update sweep is used. An explicit transitive target
without a direct parent, conflicting explicit targets, and no-op remediation
require manual intervention rather than a guessed version or empty PR.

`updates` contains informational `package`, `current`, `wanted`, and `latest`
versions from `npm outdated`. Neither these suggestions nor lower-severity
findings alone trigger automatic updates.

## Portable command interface

The Python tools do not read GitHub Actions environment variables, write job
outputs or step summaries, or emit workflow command annotations. They accept
explicit CLI inputs, write ordinary JSON files, and use exit codes. The workflow
owns event/branch restrictions, authentication setup, translating JSON fields
into job outputs, and publishing Markdown summaries and warning annotations.

The PR publisher requires explicit repository and bot inputs, with Git and `gh`
authentication configured by its caller:

```sh
python tools/dependency_audit/src/prepare_pr.py --report audit.json --outcome preparation.json --repository owner/repository --bot 'dependency-app[bot]'
```

Only the workflow decides when to invoke this publishing command. The script
does not infer permission to publish from an event or branch environment
variable. Its audited-baseline, stale-report, branch-ownership, and safe-reuse
checks apply independently of its execution environment.

`--package-manager-environment PATH` optionally supplies a JSON object mapping
environment variable names to string values for package manager subprocesses.
Without it, subprocesses inherit the caller's environment. The workflow creates
this file with app authentication tokens removed; the Python code has no
platform-specific credential-variable list. This file is not a workflow artifact.

The result evaluator takes a policy mode and explicit operation statuses:

```sh
python tools/dependency_audit/src/audit_result.py --report audit.json --result result.json --mode check --audit-status success
python tools/dependency_audit/src/audit_result.py --report audit.json --result result.json --mode maintenance --audit-status success --preparation-status success --preparation-outcome reused --pr-url https://github.com/owner/repository/pull/123
```

`check` requires no blocking findings. `maintenance` also permits actionable
findings when updates have been prepared and unfixable findings with warnings.
The workflow maps PR/manual events to `check` and scheduled events to
`maintenance`. Operation statuses are `success`, `failure`, `skipped`, or
`cancelled`. Optional `--preparation-detail` adds a diagnostic message.

The result JSON contains `success` (boolean), `message`, `warnings` (plain text
strings), and `summary` (Markdown). Warning strings retain their original
characters and newlines; the workflow escapes them when creating annotations.
The evaluator prints its pass/fail status and exits nonzero when the policy fails,
including when its input report is missing or invalid.

## Workflow and final result

The workflow retains PRs targeting `main`, manual dispatch, and Sunday 05:00 UTC
(`0 5 * * 0`) scheduled runs. Its three jobs have separate responsibilities:

1. **Audit dependencies** executes every registered audit once in reporting mode,
   publishes the full `dependency-audit-report` artifact (avoiding job-output size
   limits), and extracts `status`, `commit`, and `actionable` job outputs from JSON. It
   succeeds with findings and fails on technical errors.
2. **Prepare dependency update PR** consumes the saved report only on scheduled
   default-branch runs where the default branch is `main`, the audit succeeded,
   and a blocking finding has remediation information. It never reruns audits.
   It exposes `outcome` (`created`, `updated`, `reused`, `could-not-prepare`),
   `url`, and JSON-encoded `detail` outputs, plus a diagnostic outcome artifact.
   Failures before the script starts are reported through the failed job result.
3. **Dependency audit result** evaluates the preceding job results even when
   either failed or preparation was skipped, unless the workflow was cancelled.
   It selects the evaluator's policy mode and passes statuses through CLI arguments,
   then writes warning annotations and a Markdown summary from the result JSON with actual findings,
   unavailable fixes, preparation details, and the update PR URL when available.
   Technical failures are never hidden with `continue-on-error`.

| Situation                                             | PR / manual run               | Scheduled run                                      |
| ----------------------------------------------------- | ----------------------------- | -------------------------------------------------- |
| Clean or optional updates only                        | Success, informational output | Success, informational output                      |
| Findings below threshold                              | Success with warnings         | Success with warnings                              |
| Blocking findings with actionable fixes               | Failure                       | Success only if preparation succeeds with a PR URL |
| Blocking findings with no available fix               | Failure                       | Success with explicit unresolved warnings          |
| Technical audit error / missing report                | Failure                       | Failure                                            |
| Failed or unexpectedly skipped actionable preparation | Not run                       | Failure                                            |

Mixed actionable and unfixable findings require a successfully prepared PR and
warnings for the unfixable findings. Preparation does not establish that any
vulnerability is resolved: the regular PR checks must confirm the result.

Manually configure branch protection/rulesets to require **Dependency audit
result** after this check has run. Replace the old audit-job requirement if
present; retain the normal Code quality requirement. The audit job deliberately
passes with findings and the preparation job is scheduled-only, so neither is
the dependency gate. Workflow changes do not configure branch protection.

## Combined update PR and safe reuse

All affected modules share one branch, `dependencies/automated-update`, and one
PR targeting `main`. Separate package/module/ecosystem PRs would be blocked by
each other's repository-wide security findings. These branches are not excluded
from Dependency audit or Code quality checks. There is no automatic approval or
merge.

The audited commit is the baseline. The updater checks remote `main` before
preparing changes, immediately before publishing, and after pushing; stale
reports fail and require a fresh run. Scheduled preparation is serialized.
Actual manifest and lockfile changes determine the description's previous and
proposed versions, dependency type, and patch/minor/major classification.
Descriptions group changes by ecosystem/module, deduplicate advisories, flag
major updates for compatibility review, list unavailable fixes, and end with a
Result section. No application source changes are generated.

An appropriate open PR is reused or updated. An existing branch is changed only
if its commits beyond the audited baseline were authored and committed by the
configured app bot and touch registered dependency files. Main is merged and
new dependency changes are appended to the existing history; pushes never use
force. Human commits, conflicting merges, concurrent branch changes, an orphan
branch without an open PR, or an unexpected PR base/head stop preparation with
an explicit diagnostic. No human commits are discarded. Resolve these cases
manually before another scheduled attempt.

Manual PR text outside the generated section is preserved. The generated
section is checksummed; manual edits inside it stop automated updates instead
of being overwritten. The updater also checks for concurrent description edits.
If publication partially succeeds (for example, a branch push succeeds but the
PR API fails), the run fails explicitly; inspect the reported state and repair
the branch/PR manually. The next run will not blindly replace an orphan branch.

## GitHub App for update PRs

1. Register a GitHub App in the account/organization's **Settings > Developer
   settings > GitHub Apps**. Set the homepage to the repository URL, disable
   webhooks, and restrict installation to the intended account/organization.
2. Grant repository **Contents: Read and write** and **Pull requests: Read and
   write**, plus the automatically granted Metadata read access. No Actions or
   Workflows write permission is needed.
3. Install it for **Only select repositories**, selecting this repository.
4. In repository **Settings > Secrets and variables > Actions**, store its Client
   ID as the variable `DEPENDENCY_APP_CLIENT_ID` and its complete PEM private key
   as the secret `DEPENDENCY_APP_PRIVATE_KEY`.

Only the trusted scheduled preparation job creates an installation token using
`actions/create-github-app-token`. It explicitly requests Contents and Pull
requests write access, scoped to this repository. Both Git publication and PR
API calls use that token so PR-triggered checks execute normally. Bot identity
comes from the app slug and GitHub's numeric bot-user ID. Credentials are not
persisted in Git configuration or passed to npm subprocesses. PR and manual jobs
have only read access and receive no app credentials; the workflow's ordinary
`GITHUB_TOKEN` remains read-only.

References: [registering a GitHub App](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app),
[installation tokens and app bot identity](https://github.com/actions/create-github-app-token),
and [workflow triggering rules](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).

## Registering another ecosystem

Implement a standalone audit script and register `(ecosystem, filename)` in
`CHECKS` in `src/check_deps.py`. Each script must accept `--report`, `--reporting`,
`--commit`, `--audit-level`, and `--prepare-environment`, emit the same versioned report, and distinguish
findings from technical errors. Audit each module once, retaining partial
results on failure. Add required toolchains to the audit workflow job.

To support automated remediation, register the ecosystem in `REMEDIATORS` in
`src/remediation.py` with a planner, applier, actual dependency snapshot reader,
and permitted manifest/lockfile names. Snapshots follow the shared inventory
contract including package, version, location, and direct/transitive type.
Appliers accept the caller-supplied package manager environment as their third
argument, without applying CI-specific defaults or filtering.
Add toolchains to preparation and tests for target selection and actual changes.
Keep all ecosystems in the same combined PR. An actionable finding with no
registered remediator fails explicitly; do not silently omit it. Audit-only
ecosystems can report unavailable remediation as null.

## Focused tests

```sh
python -m unittest discover -s tools/dependency_audit/tests -v
```

Tests use fixture npm responses, mocked GitHub operations, and temporary local
Git remotes. They do not perform live audits, contact package registries, publish
branches to GitHub, or create real PRs. Follow `AGENTS.md` for restrictions on
aggregate QA and local audits.
