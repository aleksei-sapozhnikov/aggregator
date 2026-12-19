# Dependency audit

Run all registered dependency checks from the repository root:

```sh
make deps-audit
python tools/dependency_audit/src/check_deps.py
```

The runner starts each check in a separate Python process, streams its output,
and prints a final summary. Nonzero exits and failures to start are reported
without stopping subsequent checks. The runner exits nonzero if any check fails.
Currently only npm is registered. Java, Python, and Go audits are not implemented.

To add an ecosystem, implement a standalone check script and register its name
and filename in `CHECKS` in `src/check_deps.py`. Checks must exit zero on success
and nonzero on failure. Add any required toolchains to the Dependency audit
workflow when registering a new check.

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

## GitHub App for update PRs

The current workflow only audits dependencies; it does not update packages or
create PRs. A future update workflow can use a GitHub App installation token to
push its update branch and open or update a PR, triggering both Code quality and
Dependency audit on PRs to `main`.

1. In the account or organization's **Settings > Developer settings > GitHub
   Apps**, register an app. Set its homepage to the repository URL, disable the
   webhook, and restrict installation to your account or organization.
2. Grant repository permissions **Contents: Read and write** and **Pull requests:
   Read and write**. Keep the automatically granted metadata access; no Actions
   or Workflows write permissions are needed for dependency manifest updates.
3. Install the app using **Only select repositories**, selecting this repository.
4. Generate a private key from the app settings. In the repository's **Settings >
   Secrets and variables > Actions**, save the app's Client ID as the variable
   `DEPENDENCY_APP_CLIENT_ID` and the complete PEM key as the secret
   `DEPENDENCY_APP_PRIVATE_KEY`. Do not commit the key.

In an update workflow triggered by schedule or manual dispatch on `main`, create
the token before the steps that push changes or create PRs:

```yaml
- name: Create dependency app token
  id: app-token
  uses: actions/create-github-app-token@v3
  with:
    client-id: ${{ vars.DEPENDENCY_APP_CLIENT_ID }}
    private-key: ${{ secrets.DEPENDENCY_APP_PRIVATE_KEY }}
    permission-contents: write
    permission-pull-requests: write
```

With no owner or repository override, the token is scoped to this repository.
Use `${{ steps.app-token.outputs.token }}` for the checkout that will push the
update branch and as `GH_TOKEN` for `gh pr create` or `gh pr edit`. Authenticate
both Git pushes and PR operations with the app token.

Keep the existing PR audit job read-only, without app credentials. Restrict the
write-capable update job to trusted `main` runs; do not mint app tokens in PR
jobs. No PR approval or automatic merge is part of this setup.

References: [registering a GitHub App](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app),
[creating an installation token in Actions](https://github.com/actions/create-github-app-token),
and [workflow triggering rules](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).
