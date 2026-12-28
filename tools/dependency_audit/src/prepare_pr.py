"""Publish a single combined update branch from explicit audit and repository inputs."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from audit_report import actionable, read_report, write_json
from remediation import (
    REMEDIATORS,
    dependency_changes,
    description,
    module_directory,
    plan,
    replace_description,
)

BRANCH = "dependencies/automated-update"
TITLE = "Update dependencies with security findings"


def command(arguments: list[str], root: Path) -> str:
    return subprocess.check_output(
        arguments, cwd=root, text=True, stderr=subprocess.PIPE
    ).strip()


def git(root: Path, *arguments: str) -> str:
    return command(["git", *arguments], root)


def api(
    root: Path,
    repository: str,
    endpoint: str,
    method: str = "GET",
    payload: dict | None = None,
):
    arguments = ["gh", "api", f"repos/{repository}/{endpoint}", "--method", method]
    if payload is None:
        return json.loads(command(arguments, root))
    # JSON stdin keeps package/advisory text out of shell evaluation.
    result = subprocess.run(
        arguments + ["--input", "-"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
    )
    return json.loads(result.stdout)


def existing_pr(pulls: list[dict], repository: str) -> dict | None:
    if not pulls:
        return None
    if len(pulls) != 1:
        raise ValueError("Multiple open PRs use the automation branch")
    pull = pulls[0]
    if (
        pull["base"]["ref"] != "main"
        or pull["head"]["repo"]["full_name"] != repository
        or pull["head"]["ref"] != BRANCH
    ):
        raise ValueError("Existing update PR has an unexpected base or head")
    return pull


def verify_owned_history(
    root: Path, baseline: str, head: str, email: str, allowed: set[str]
) -> None:
    commits = git(root, "rev-list", f"{baseline}..{head}").splitlines()
    for commit in commits:
        authors = git(root, "show", "-s", "--format=%ae%n%ce", commit).splitlines()
        if authors != [email, email]:
            raise ValueError(
                "Existing update branch has human contributions; update it manually"
            )
        files = git(
            root,
            "diff-tree",
            "--root",
            "--no-commit-id",
            "--name-only",
            "-r",
            "--cc",
            commit,
        ).splitlines()
        if not set(files) <= allowed:
            raise ValueError(
                "Existing update branch contains changes outside dependency files"
            )


def assert_fresh(root: Path, report: dict) -> None:
    remote = git(root, "ls-remote", "origin", "refs/heads/main").split()
    if not remote or remote[0] != report["commit"]:
        raise ValueError("Stale audit report: main moved; wait for a fresh audit")


def prepare(
    root: Path,
    report: dict,
    repository: str,
    bot: str,
    progress: dict | None = None,
    package_environment: dict[str, str] | None = None,
) -> dict:
    if report["status"] == "error" or not actionable(report):
        raise ValueError(
            "Preparation requires a successful audit with actionable blocking findings"
        )
    if git(root, "status", "--porcelain"):
        raise ValueError("Preparation requires a clean checkout")
    if git(root, "rev-parse", "HEAD") != report["commit"]:
        raise ValueError("Checkout does not match the audited baseline")
    assert_fresh(root, report)
    owner = repository.split("/", 1)[0]
    pulls = api(
        root,
        repository,
        "pulls?"
        + urlencode({"state": "open", "head": f"{owner}:{BRANCH}", "per_page": 100}),
    )
    pull = existing_pr(pulls, repository)
    if pull and progress is not None:
        progress["url"] = pull["html_url"]
    remote = git(root, "ls-remote", "origin", f"refs/heads/{BRANCH}").split()
    if bool(remote) != bool(pull):
        raise ValueError(
            "Automation branch and open PR do not match; inspect the existing branch manually"
        )
    user = json.loads(command(["gh", "api", f"users/{bot}"], root))
    email = f"{user['id']}+{bot}@users.noreply.github.com"
    git(root, "config", "user.name", bot)
    git(root, "config", "user.email", email)
    allowed = set()
    for module in report["modules"]:
        directory = module_directory(root, module)
        if module["ecosystem"] in REMEDIATORS:
            files = REMEDIATORS[module["ecosystem"]][3]
            allowed.update(
                (directory / file).relative_to(root).as_posix() for file in files
            )
    head = None
    if pull:
        git(root, "fetch", "origin", f"refs/heads/{BRANCH}")
        head = git(root, "rev-parse", "FETCH_HEAD")
        if head != remote[0] or head != pull["head"]["sha"]:
            raise ValueError(
                "Update branch moved while preparing; retry with a fresh run"
            )
        verify_owned_history(root, report["commit"], head, email, allowed)
        # Validate ownership of generated text before making any remote changes.
        replace_description(pull.get("body") or "", pull.get("body") or "")
    combined = plan(report)
    for module, operations in combined:
        directory = module_directory(root, module)
        _, apply, snapshot, _ = REMEDIATORS[module["ecosystem"]]
        if snapshot(directory) != module["dependencies"]:
            raise ValueError(
                f"Dependency files differ from audited inventory: {module['path']}"
            )
        apply(directory, operations, package_environment)
        if not dependency_changes(module["dependencies"], snapshot(directory)):
            raise ValueError(
                f"Actionable remediation produced no dependency changes in {module['path']}; manual review required"
            )
    changed_files = set(git(root, "diff", "--name-only").splitlines())
    if not changed_files <= allowed:
        raise ValueError("Package manager changed files outside the dependency scope")
    if not changed_files:
        raise ValueError(
            "Actionable remediation produced no dependency changes; manual review required"
        )
    changes = []
    for module in report["modules"]:
        if module["ecosystem"] not in REMEDIATORS:
            continue
        snapshot = REMEDIATORS[module["ecosystem"]][2]
        entries = dependency_changes(
            module["dependencies"], snapshot(module_directory(root, module))
        )
        if entries:
            changes.append((module, entries))
    if not changes:
        raise ValueError(
            "No actual dependency versions changed; refusing an empty update PR"
        )
    body = description(report, changes)
    if pull:
        body = replace_description(pull.get("body") or "", body)
    git(root, "add", "--", *sorted(changed_files))
    git(root, "commit", "-m", "Update dependencies with security findings")
    desired = git(root, "rev-parse", "HEAD")
    outcome = "created"
    if pull:
        git(root, "switch", "--detach", head)
        # Append a merge/update instead of rebasing or force-pushing an old PR.
        git(root, "merge", "--no-edit", report["commit"])
        git(
            root,
            "restore",
            "--source",
            desired,
            "--staged",
            "--worktree",
            "--",
            *sorted(allowed),
        )
        if git(root, "diff", "--cached", "--name-only"):
            git(root, "commit", "-m", "Refresh dependency security updates")
        outcome = "reused" if git(root, "rev-parse", "HEAD") == head else "updated"
    assert_fresh(root, report)
    if pull:
        current = git(root, "ls-remote", "origin", f"refs/heads/{BRANCH}").split()
        if not current or current[0] != head:
            raise ValueError(
                "Update branch changed before publication; refusing to overwrite it"
            )
    # An ordinary push rejects concurrent changes. Never force-push.
    git(root, "push", "origin", f"HEAD:refs/heads/{BRANCH}")
    # Recheck after the push as well: a main race must not be reported successful.
    assert_fresh(root, report)
    published = git(root, "ls-remote", "origin", f"refs/heads/{BRANCH}").split()
    if not published or published[0] != git(root, "rev-parse", "HEAD"):
        raise ValueError("Update branch changed after publication; inspect it manually")
    if pull:
        latest = api(root, repository, f"pulls/{pull['number']}")
        if latest.get("body") != pull.get("body") or latest["state"] != "open":
            raise ValueError(
                "PR was edited or closed during preparation; inspect it manually"
            )
        existing_pr([latest], repository)
        result = api(
            root, repository, f"pulls/{pull['number']}", "PATCH", {"body": body}
        )
    else:
        result = api(
            root,
            repository,
            "pulls",
            "POST",
            {"title": TITLE, "head": BRANCH, "base": "main", "body": body},
        )
    return {
        "outcome": outcome,
        "url": result["html_url"],
        "message": "PR checks must confirm remediation.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--outcome", type=Path, required=True)
    parser.add_argument(
        "--repository", required=True, help="Repository owner/name to publish to."
    )
    parser.add_argument(
        "--bot",
        required=True,
        help="Bot login used to verify ownership of existing updates.",
    )
    parser.add_argument(
        "--package-manager-environment",
        type=Path,
        help="Optional JSON object containing the complete package manager subprocess environment.",
    )
    args = parser.parse_args()
    result = {"outcome": "could-not-prepare", "url": "", "message": ""}
    try:
        report = read_report(args.report)
        environment = None
        if args.package_manager_environment:
            environment = json.loads(
                args.package_manager_environment.read_text(encoding="utf-8")
            )
            if not isinstance(environment, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in environment.items()
            ):
                raise ValueError(
                    "Package manager environment must be a JSON object of strings"
                )
        # Use a separate worktree so input and result files stay outside the updates.
        root = Path.cwd().resolve()
        with tempfile.TemporaryDirectory() as temporary:
            worktree = Path(temporary) / "update"
            git(root, "worktree", "add", "--detach", str(worktree), report["commit"])
            try:
                result = prepare(
                    worktree,
                    report,
                    args.repository,
                    args.bot,
                    result,
                    environment,
                )
            finally:
                git(root, "worktree", "remove", "--force", str(worktree))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as error:
        result["outcome"] = "could-not-prepare"
        detail = (
            error.stderr
            if isinstance(error, subprocess.CalledProcessError)
            else str(error)
        )
        result["message"] = f"Could not prepare dependency update PR: {detail}"
        print(result["message"])
    write_json(args.outcome, result)
    return int(result["outcome"] == "could-not-prepare")


if __name__ == "__main__":
    raise SystemExit(main())
