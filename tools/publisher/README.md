# Publisher

Publisher executes a reviewed publication schedule for the Aggregator repository.
It uses one AWS EventBridge watchdog, a Lambda worker, and durable S3/DynamoDB
state. Scheduled operations include GitHub pull requests, squash merges,
releases, and project metadata. The system verifies source branches and enforces
publication constraints before changing GitHub state.

## Preparation and operations

Planning permits PR open/merge times from **09:00 through 20:30** local
(`Europe/Belgrade`). The watchdog may start overdue events through **23:59** local time
on an eligible day, including delayed operations scheduled at 20:30.
At midnight it defers pending events until 09:00 the next eligible day.
At midnight after the final eligible day it pauses an incomplete queue
and reports a missed deadline. Existing snapshots with the standard
09:00–22:00 execution window automatically receive the extended window
after the runtime update; their scheduled event times remain unchanged. Runtime changes require deploying the Lambda package; a Git commit
alone does not update the deployed worker.

The preferred input is an ordered JSON `operations` plan. See
[`examples/operations-plan.json`](examples/operations-plan.json) for the
explicit PR and release workflow. The older `pull_requests` / `releases`
format remains readable for archived plans and snapshots.

Each `{"type":"pull_request"}` operation has a branch, title, `body` or `body_file`,
and local `open` and `merge` times. Publisher emits two ordered events,
resolves the actual PR through GitHub, and never infers a release from the
branch name. The optional `milestone` on a PR assigns a GitHub milestone;
without it, milestone association is skipped. The older `pr` spelling is
accepted as an alias for previously prepared plans.

Each `{"type":"release"}` operation has a tag, title, `notes` or
`notes_file`, and a local `publish` time. It runs independently after all
preceding operations are complete. The tag targets the current `main` HEAD
at the start of that operation, and its selected commit SHA is persisted so
retries do not silently move the tag. The release description begins with
the prepared Markdown, followed by GitHub's generated `What's Changed`
and `Full Changelog` sections. GitHub chooses the comparison baseline by
default; a release may specify `previous_tag` to request a custom baseline.
There is no global `previous_published_tag`, version-name inference, or
requirement that an earlier release belongs to the Publisher queue.

Plan-relative `body_file` and `notes_file` values are read from the local
directory containing `plan.json` when the plan is compiled. Their text is
embedded in the immutable JSON snapshot uploaded to S3; the Markdown files
are not uploaded separately. Lambda reads the snapshot and requires no local
Markdown files.

**Compatibility:** The running queue uses explicit format-2 operations.
The CLI retains read support for historical format-1 snapshots, but does not
offer a migration command. Switching an active queue between snapshot formats
is explicitly prohibited. Completed operations and durable publication
identities must remain unchanged when updating the plan.

All plan-relative `body_file` and `notes_file` paths must resolve locally
during compilation.

From `tools/publisher`:

```powershell
python publisher.py validate ../../.local/publisher/publisher_plan/plan.json
python publisher.py preview ../../.local/publisher/publisher_plan/plan.json --html ../../.local/publisher/publisher_plan/calendar-preview.html
```

Only an operator with the `aggregator-admin` AWS profile should stage or
activate a reviewed plan:

```powershell
python publisher.py pause  # Only if an existing queue is running
python publisher.py apply ../../.local/publisher/publisher_plan/plan.json
python publisher.py calendar --live --output ../../.local/publisher/publisher_plan/calendar-live.html
python publisher.py resume # Only after reviewing the staged plan
```

`apply` treats `plan.json` as the **complete desired remaining schedule**:
unstarted operations may be inserted, changed, reordered, or removed.
It preserves completed or durably started operations from the active AWS
snapshot even if the supplied JSON omits or changes them. Already-started
entries in the JSON are ignored with a warning. Unstarted operations with
scheduled times in the past are **retained**, with a warning; they are not
marked completed or silently skipped. A partially opened PR or release is
never silently discarded. If the next pending event is due in less than
20 minutes or already overdue, `apply` warns; it does not run until
`resume` is invoked. The watchdog executes overdue events in queue order
within the configured execution window and date range. A delayed PR merge
still requires at least 60 minutes since its actual GitHub `created_at`.

The new immutable S3 snapshot and reconciled DynamoDB progress are staged
together while publication remains paused. `resume` explicitly enables
processing. The worker runs every 15 minutes; due times are targets, not
hard execution guarantees. Check `calendar --live` and review warnings before
resuming publication.

## Publication behavior and recovery

Publisher opens PRs in queue order and requests squash merges using the latest
GitHub PR head SHA. To keep stacked PRs free of commits from already published
branches, the worker checks the planned source branch **before opening a PR**
and again before its merge attempt. The plan's `expected_source_commits`
counts the commits belonging to that PR, not its stacked ancestors.

If the branch does not contain exactly that many commits ahead of current
`main`, with nothing behind, **the Lambda runs Git itself**. It fetches
`main` and the queued branch into an isolated temporary working directory,
verifies their SHAs and linear owned-commit suffix, and runs
`git rebase --onto <main-sha> <original-head>~N`. The new head is pushed
only with `--force-with-lease` after checking both remote refs a second
time. A conflict, missing commit, changed ref, or failed push leaves the
branch unchanged on GitHub. On a verified rebase conflict during opening,
Publisher creates a draft PR (or reconciles the existing PR), persists its
identity, and immediately sends an alert with the conflicting file paths.
The draft may include earlier stacked changes and must not be merged.
The next merge event remains pending. Publisher does not rerun Git for the
same conflicting source and main SHAs; it rechecks when either changes.
After resolving the branch, verify the diff and mark the draft ready for
review. Merge still requires successful branch preparation and GitHub
eligibility. Other Git failures retain the retry policy; diagnostics
identify the Git subcommand and safe failure category, never raw stderr.

The Git executable and its HTTPS helper ship in an Amazon Linux 2023
Lambda Layer, built with Docker or Podman for Python 3.12 on x86_64. No GitHub
Actions rebase workflow, extra GitHub token, or new external service is
required. The existing repository PAT needs permission to force-update
the unprotected queued source branches. Token values are used via an
ephemeral askpass helper and are never included in command arguments
or diagnostic output.

GitHub still enforces CI, reviews, squash merge eligibility, and at
least **60 actual minutes** from GitHub PR creation to merge. If GitHub
rejects a merge, Publisher does not merge `main` into a queued source
branch; it reevaluates the branch on the next invocation. The former
`Update branch` fallback remains only for legacy queue entries.
Lambda runtime changes require a separate package build and OpenTofu
deployment; applying the publication JSON does not update the Lambda.

PR identity is saved in DynamoDB as soon as opening succeeds, before milestone
or Project association. Optional metadata failures are warnings and never
prevent PR publication. If an invocation is interrupted after GitHub creates
a PR but before the number is saved, the next run searches GitHub for the
existing PR rather than creating a duplicate.

A GitHub merge refusal, transport error, or runtime failure leaves the
event pending for the next watchdog invocation. A confirmed rebase conflict
instead waits for resolution without repeating Git against unchanged refs. Later
events do not overtake it. After three failed attempts Publisher sends an
alert, then continues retrying while the execution window remains open.
Repeated alerts for the same reason are deduplicated. It pauses only when the
configured final deadline is missed or when an operator explicitly pauses it.
Errors cannot be bypassed by moving on to a later PR.

## Private Codex preparation guidance

Codex instructions, PR templates/examples, publication task templates and
release-note templates/examples are stored outside Git in the private
versioned Publisher S3 bucket.
The local directory is **`<repository-root>/.local/publisher/codex-publication-preparation/`**.
It is already covered by `.gitignore`.

The only intended preparation workspace is `<repository-root>/.local/publisher/`.
Create a **pinned, detached reference worktree** at
`.local/publisher/reference-dev/` from the verified GitHub `origin/dev`
commit before reconstructing publication branches. It preserves the current
`AGENTS.md`, Makefile, Publisher implementation and QA guidance while Codex
works in older branch worktrees; it does not replace or move the private
Markdown bundle in `.local/publisher/codex-publication-preparation/`.
Record the pinned SHA and do not silently move the reference after beginning
preparation. If a reference worktree already exists, inspect its SHA and
working-tree status before deciding whether to reuse or replace it.
Do not use the primary checkout for release branch checkouts.

The JSON plan and outputs go under `.local/publisher/publisher_plan/`, and
isolated preparation worktrees under `.local/publisher/worktrees/`.

The seven required Markdown files are:

- `codex-instructions.md` — publication preparation procedure
- `pull-request-template.md` — PR body format
- `pull-request-example.md` — example based on a merged repository PR
- `release-notes-template.md` — release note format
- `release-notes-example.md` — previous release notes example
- `publication-task-template.md` — reusable Codex request with baseline, versions, and schedule inputs
- `publication-task-example.md` — sample requests for a new series and continuation

For each Codex request, provide the path to `codex-instructions.md`
relative to the active repository root, then set source/baseline refs,
version numbering, and either a deadline or PR merge pace in
`publication-task-template.md`. Codex resolves the other guidance files
relative to that explicitly supplied instruction path, not from a fixed
working directory. The examples are illustrative and must be verified.

From `tools/publisher`, select `aggregator-admin` to manage the guidance bundle:

```powershell
$env:AWS_PROFILE = "aggregator-admin"
python notes.py push         # Upload all seven files as one versioned S3 ZIP
python notes.py pull         # Download when the local directory does not exist
python notes.py pull --force # Replace a local directory deliberately
```

The remote object is
`s3://aggregator-publisher-data-905418096305-eu-central-1/operator/codex-publication-preparation.zip`.

The preparation request is a short parameter list. `From` and `To` are
authoritative; an unpublished baseline must not be
silently replaced by the latest published tag. Complex initiatives should
be broken into focused multi-PR patch releases, not one giant PR or release.
Each publication branch requires explicit, branch-specific Make QA under the
narrow exception in the repository's `AGENTS.md`. The main checkout remains
unchanged throughout preparation.
For this workflow, the Make QA exception also covers the offline subcommands
called by the existing checks (including `tofu fmt`, `tofu init -backend=false`,
`tofu validate`, and `make -n qa-check`). It does not permit infrastructure
plans/applies, AWS access, deployment, or changes to remote resources.
When approval is required for a destructive local branch/worktree change,
Codex must ask a concise explicit question stating the target, effect,
backup/safety step, and exact approval requested, instead of posting an
incomplete long-form report.

Each `push` packages the seven expected files; unrelated files in the local
directory are not uploaded. Uploads use the stored `.remote-etag` for
conditional writes. Run `pull` before modifying a copy on a second machine; use `push --force`
only when explicitly overriding the remote version is intended. S3 object
versioning retains previous revisions. Both `push` and `pull` (including
`--force`) display the target and require entering exactly `yes` before
any AWS request or local changes. Any other response or missing interactive
input cancels the operation. Codex itself must never call AWS.

To edit publication material or the publication schedule, use the Publisher
CLI and the JSON plan. `notes.py` is for private preparation guidance only.

## Retrying a blocked publication

A non-retryable validation failure pauses the queue and records the blocked
event. Investigate and fix the failure before retrying. For a blocked event
scheduled **today**, during the configured execution window, an operator can
explicitly resume the same pending event without rewriting its schedule:

```powershell
$env:AWS_PROFILE = "aggregator-admin"
python publisher.py resume --retry-blocked
```

This requires the queue to be paused, the latest recorded error to match the
next pending event, and no active execution lease. The normal `resume` warns about events that are overdue or
due soon rather than rejecting them. The watchdog performs the retry
on its next run; check `publisher.py calendar --live` and CloudWatch for the
outcome. If the scheduled day or execution window has passed, prepare a new
reviewed plan instead of bypassing the queue's safety checks.

## Infrastructure and safety

See [`infra/README.md`](infra/README.md) for the independent IAM
administration and workload roots. Infrastructure is deployed separately
from publication plans; updating a plan does not require OpenTofu or rebuilding
Lambda. Build the Lambda ZIP and Git Layer with
`python publisher.py build --git-layer` before a runtime deployment.
The builder prefers Docker, then falls back to Podman if Docker is absent.
A working container engine is needed only when rebuilding the Git Layer, not for local
`validate`, `apply`, `resume`, or normal publication-plan changes.

The worker enforces the configured activation date before processing the
publication queue.

Use `python -m unittest discover -s tests -v` for offline checks. Code QA
includes this Publisher.
